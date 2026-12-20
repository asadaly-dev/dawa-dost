"""Dawa Dost - Live medicine search (Streamlit + SenseNova LLM + web search tool)

Run:
    pip install -r requirements.txt
    $env:SENSENOVA_API_KEY="your-sensenova-api-key"
    streamlit run app.py
"""

import html
import ipaddress
import json
import os
import re
import socket
from urllib.parse import urlparse

import requests
import streamlit as st
from openai import OpenAI

BASE_URL = os.getenv("SENSENOVA_BASE_URL", "https://token.sensenova.ai/v1")
MODEL = os.getenv("SENSENOVA_MODEL", "sensenova-6.9-flash")
MAX_HISTORY = 12  # last N chat messages sent to the model
MAX_TOOL_ROUNDS = 4  # max search/open-page rounds per question

DISCLAIMER = (
    "⚠️ یہ صرف معلومات ہے، ڈاکٹر کا مشورہ نہیں۔ / "
    "This is information, not medical advice."
)

SYSTEM = f"""You are Dawa Dost, a medicine information assistant for people in Pakistan.
- Reply in the user's language: Urdu, Roman Urdu, or English. Keep it simple and short.
- For EVERY medicine the user mentions, call the search_web tool first. If the snippets are
  not enough, call fetch_page on one or two trusted results. Prefer trusted sources:
  DRAP (drap.gov.pk), NHS, MedlinePlus, Mayo Clinic, drugs.com, WHO. Search with the
  brand + "Pakistan" when it looks like a local brand (e.g. "Risek 40mg Pakistan").
  Base your answer only on what the tools returned.
- Never guess medicine facts. If search finds nothing reliable, say so in one or two plain
  sentences (no headings) and suggest asking a pharmacist.
- When you do have information, use EXACTLY these markdown headings, each followed by 1-4
  short bullet points ("- "), in this order (skip a heading only if nothing reliable was found):
  ### 💊 Dawai
  ### 🎯 Istemal
  ### 🕒 Kaise lein
  ### ⚠️ Side effects
  ### 🚫 Ehtiyat
  Under "Dawai" give brand name(s) and salt/composition.
- Never diagnose, never prescribe, never change doses.
- End every answer with: {DISCLAIMER}"""

# ---------- Rule-based emergency check (runs BEFORE the LLM) ----------
RED_FLAG_PHRASES = [
    "chest pain", "seene mein dard", "سینے میں درد",
    "can't breathe", "cannot breathe", "saans nahi aa", "سانس نہیں",
    "heavy bleeding", "bohat khoon", "زیادہ خون",
    "unconscious", "behosh", "بے ہوش",
    "suicide", "khudkushi", "خودکشی",
    "overdose", "zehar", "زہر",
]
EMERGENCY_MSG = (
    "🚨 **یہ ایمرجنسی ہو سکتی ہے۔ ابھی قریبی ہسپتال کی ایمرجنسی جائیں یا 1122 پر کال کریں۔**\n\n"
    "**This may be an emergency. Go to the nearest ER now or call 1122.**"
)

EXAMPLES = [
    ("💊 Panadol kis liye hai?", "Panadol kis cheez ke liye hai?"),
    ("🧪 Augmentin kaise lein?", "Augmentin kaise leni chahiye?"),
    ("🔥 Risek ke side effects", "Risek ke side effects batao"),
    ("🩹 Brufen ki ehtiyat", "Brufen 400 ke warnings kya hain?"),
]

SECTION_KIND = {"💊": "brand", "🎯": "blue", "🕒": "indigo", "⚠": "amber", "🚫": "red"}


# ---------- Helpers ----------
def get_server_key() -> str:
    """API key from Streamlit secrets (deployed) or environment variable (local)."""
    try:
        key = st.secrets.get("SENSENOVA_API_KEY", "")
    except Exception:
        key = ""
    key = key or os.getenv("SENSENOVA_API_KEY", "")
    # remove stray spaces, newlines and (smart) quotes that break the key
    return re.sub(r"[\s\"'\u201c\u201d\u2018\u2019]", "", str(key))


def is_emergency(text: str) -> bool:
    t = text.lower()
    return any(p in t for p in RED_FLAG_PHRASES)


def ensure_disclaimer(text: str) -> str:
    clean = text.strip()
    if "1122" in clean or "not medical advice" in clean.lower():
        return clean
    return f"{clean}\n\n{DISCLAIMER}"


def strip_disclaimer(text: str) -> str:
    text = text.replace(DISCLAIMER, "")
    lines = [
        l for l in text.splitlines()
        if "not medical advice" not in l.lower() and "ڈاکٹر کا مشورہ نہیں" not in l
    ]
    return "\n".join(lines).strip()


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the web for medicine information. Returns titles, urls and snippets.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": "Open a web page and return its main text (first ~4000 characters).",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Full http(s) URL"}},
                "required": ["url"],
            },
        },
    },
]


def is_public_url(url: str) -> bool:
    """Block localhost / private network addresses (safety for fetch_page)."""
    try:
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        for info in socket.getaddrinfo(parts.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        return True
    except Exception:
        return False


def run_tool(name: str, args: dict, state: dict) -> str:
    if name == "search_web":
        try:
            from ddgs import DDGS

            rows = DDGS().text(str(args.get("query", "")), max_results=6)
        except Exception as exc:
            return f"Search failed: {exc}"
        out = []
        for r in rows or []:
            url, title = r.get("href", ""), r.get("title", "")
            if url:
                state["found"].setdefault(url, title or url)
            out.append(f"- {title}\n  {url}\n  {r.get('body', '')}")
        return "\n".join(out) or "No results."
    if name == "fetch_page":
        url = str(args.get("url", ""))
        if not is_public_url(url):
            return "Invalid or blocked URL."
        try:
            with requests.get(url, timeout=8, stream=True, headers={"User-Agent": "Mozilla/5.0"}) as r:
                raw = b"".join(
                    c for _, c in zip(range(40), r.iter_content(chunk_size=8192))
                )
                text = raw.decode(r.encoding or "utf-8", errors="replace")
            text = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", text)
            text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
            text = re.sub(r"\s+", " ", text).strip()
            state["opened"].setdefault(url, url)
            return text[:4000] or "Empty page."
        except Exception as exc:
            return f"Could not open page: {exc}"
    return "Unknown tool."


def run_agent(client, history, on_status) -> tuple[str, dict[str, str]]:
    """Let the model call search_web / fetch_page, then return the final answer + sources."""
    messages = [{"role": "system", "content": SYSTEM}] + history[-MAX_HISTORY:]
    state: dict[str, dict[str, str]] = {"found": {}, "opened": {}}
    for round_no in range(MAX_TOOL_ROUNDS + 1):
        kwargs = {"tools": TOOLS} if round_no < MAX_TOOL_ROUNDS else {}
        resp = client.chat.completions.create(
            model=MODEL, messages=messages, temperature=0.2, max_tokens=2000, **kwargs
        )
        msg = resp.choices[0].message
        calls = msg.tool_calls or []
        if not calls:
            text = re.sub(r"(?s)<think>.*?</think>", "", msg.content or "").strip()
            return (
                ensure_disclaimer(text or "No response generated."),
                {**state["opened"], **state["found"]},
            )
        messages.append(
            {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"},
                    }
                    for c in calls
                ],
            }
        )
        for c in calls:
            try:
                args = json.loads(c.function.arguments or "{}")
            except Exception:
                args = {}
            on_status(c.function.name, args)
            messages.append(
                {"role": "tool", "tool_call_id": c.id, "content": run_tool(c.function.name, args, state)}
            )
    raise RuntimeError("Too many tool rounds")


# ---------- Tiny markdown -> HTML (dir="auto" so Urdu is RTL, English LTR) ----------
def inline(s: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(s))


def md_to_html(text: str) -> str:
    out, in_list = [], False
    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"^[-*•]\s+(.*)", line)
        if m:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f'<li dir="auto">{inline(m.group(1))}</li>')
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if not line:
            continue
        if line.startswith("#"):
            out.append(f'<h4 dir="auto">{inline(line.lstrip("#").strip())}</h4>')
        else:
            out.append(f'<p dir="auto">{inline(line)}</p>')
    if in_list:
        out.append("</ul>")
    return "".join(out)


def render_answer(text: str) -> str:
    body = strip_disclaimer(text)
    first, *secs = re.split(r"(?m)^###\s+", body)
    parts = []
    if first.strip():
        parts.append(f'<div class="plain">{md_to_html(first)}</div>')
    for sec in secs:
        head, _, rest = sec.partition("\n")
        icon, _, title = head.strip().partition(" ")
        if not title:
            icon, title = "•", icon
        kind = next((v for k, v in SECTION_KIND.items() if k in icon), "brand")
        parts.append(
            f'<div class="sec s-{kind}"><div class="sec-h"><span class="ic">{html.escape(icon)}</span>'
            f'<span dir="auto">{html.escape(title.strip("* "))}</span></div>'
            f'<div class="sec-b">{md_to_html(rest)}</div></div>'
        )
    parts.append(f'<div class="note" dir="auto">{html.escape(DISCLAIMER)}</div>')
    return f'<div class="reply">{"".join(parts)}</div>'


def render_reply(text: str, kind: str) -> str:
    if kind == "emergency":
        return (
            f'<div class="reply"><div class="alert red">{md_to_html(text)}'
            '<a class="call" href="tel:1122">📞 1122 par call karein</a></div></div>'
        )
    if kind == "error":
        return f'<div class="reply"><div class="alert amber">{md_to_html(text)}</div></div>'
    return render_answer(text)


def sources_html(sources: dict[str, str]) -> str:
    if not sources:
        return ""
    chips = "".join(
        f'<a class="src" href="{html.escape(u)}" target="_blank">🔗 {html.escape(t)}</a>'
        for u, t in list(sources.items())[:6]
    )
    return f'<div class="srcbox"><span>Sources</span>{chips}</div>'


def render_message(m: dict) -> None:
    if m["role"] == "user":
        st.markdown(
            f'<div class="u-row"><div class="u-bubble" dir="auto">{html.escape(m["content"])}</div></div>',
            unsafe_allow_html=True,
        )
    else:
        st.markdown(render_reply(m["content"], m.get("kind", "answer")), unsafe_allow_html=True)
        if m.get("sources"):
            st.markdown(sources_html(m["sources"]), unsafe_allow_html=True)


# ---------- Page + styles ----------
st.set_page_config(
    page_title="Dawa Dost",
    page_icon="💊",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@600;700;800&family=Inter:wght@400;500;600&family=Noto+Nastaliq+Urdu&display=swap');
:root{--bg:#F2F7F5;--surface:#FFFFFF;--ink:#0F2E2A;--muted:#5B7470;--line:#DCE8E4;
--brand:#0B7A66;--brand-d:#075E4F;--brand-s:#E3F3EE;
--blue:#2563A8;--blue-s:#E8F0FA;--indigo:#4C4FA8;--indigo-s:#ECECF9;
--amber:#A8690F;--amber-s:#FEF4E0;--red:#C93A3A;--red-s:#FDECEC;}
html,body,.stApp,[class*="css"]{font-family:'Inter','Noto Nastaliq Urdu',sans-serif;}
.stApp{background:var(--bg);color:var(--ink);}
#MainMenu,footer,header,[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],[data-testid="stToolbar"]{display:none !important;}
.block-container{max-width:720px;padding-top:1rem;padding-bottom:7rem;}
[data-testid="stBottom"] > div{background:var(--bg);}
/* keep header + chip columns side by side on phones */
.st-key-topbar [data-testid="stHorizontalBlock"],.st-key-chips [data-testid="stHorizontalBlock"]{flex-wrap:nowrap !important;gap:.6rem;}
.st-key-topbar [data-testid="stColumn"],.st-key-chips [data-testid="stColumn"]{min-width:0 !important;}
/* top bar */
.brand{display:flex;align-items:center;gap:12px;}
.logo{width:42px;height:42px;border-radius:13px;background:var(--brand);color:#fff;display:flex;align-items:center;justify-content:center;font-size:24px;font-weight:800;font-family:'Plus Jakarta Sans',sans-serif;}
.brand b{font-family:'Plus Jakarta Sans',sans-serif;font-size:1.25rem;font-weight:800;color:var(--ink);display:block;line-height:1.1;}
.brand small{color:var(--muted);font-size:.78rem;}
.st-key-clear button{border:1px solid var(--line);background:var(--surface);color:var(--red);border-radius:12px;font-size:.82rem;font-weight:600;padding:.3rem .5rem;}
.st-key-clear button:hover{border-color:var(--red);background:var(--red-s);color:var(--red);}
/* hero */
.hero{position:relative;overflow:hidden;background:var(--brand);color:#fff;border-radius:22px;padding:26px 24px 22px;margin:14px 0 12px;}
.hero .cap{position:absolute;right:-20px;top:16px;width:136px;height:52px;border-radius:999px;transform:rotate(-28deg);background:linear-gradient(90deg,#fff 50%,#7FD6C2 50%);}
.hero .cap.b{right:52px;top:88px;width:80px;height:30px;transform:rotate(18deg);opacity:.3;}
.hero h2{font-family:'Plus Jakarta Sans',sans-serif;font-size:1.45rem;line-height:1.25;font-weight:800;margin:0 0 8px;max-width:72%;color:#fff;}
.hero p{margin:0;font-size:.93rem;line-height:1.55;opacity:.92;max-width:78%;}
.trust{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px;}
.trust span{background:rgba(255,255,255,.16);border-radius:999px;padding:4px 12px;font-size:.76rem;}
/* example chips */
.st-key-chips button{width:100%;min-height:54px;text-align:left;justify-content:flex-start;background:var(--surface);border:1px solid var(--line);border-radius:14px;color:var(--ink);font-size:.86rem;font-weight:500;padding:.5rem .8rem;transition:border-color .15s,background .15s;}
.st-key-chips button:hover{border-color:var(--brand);background:var(--brand-s);color:var(--brand-d);}
/* messages */
.u-row{display:flex;justify-content:flex-end;margin:14px 0 8px;}
.u-bubble{background:var(--brand);color:#fff;padding:10px 16px;border-radius:18px 18px 4px 18px;max-width:82%;line-height:1.8;font-size:.95rem;}
.reply{display:flex;flex-direction:column;gap:10px;margin:6px 0 4px;}
.reply p,.reply li{margin:0;line-height:1.9;font-size:.95rem;}
.reply ul{margin:0;padding-inline-start:1.15rem;}
.reply h4{margin:0 0 4px;font-size:.95rem;}
.plain{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:14px 16px;}
.sec{background:var(--surface);border:1px solid var(--line);border-inline-start:5px solid var(--c);border-radius:6px 16px 16px 6px;padding:12px 16px 12px;}
.sec-h{display:flex;align-items:center;gap:10px;font-family:'Plus Jakarta Sans',sans-serif;font-weight:700;font-size:.98rem;margin-bottom:6px;color:var(--c);}
.sec-h .ic{width:30px;height:30px;border-radius:9px;background:var(--cs);display:flex;align-items:center;justify-content:center;font-size:16px;}
.s-brand{--c:var(--brand);--cs:var(--brand-s);background:linear-gradient(0deg,#fff,#fff);}
.s-brand .sec-h{font-size:1.08rem;}
.s-blue{--c:var(--blue);--cs:var(--blue-s);}
.s-indigo{--c:var(--indigo);--cs:var(--indigo-s);}
.s-amber{--c:var(--amber);--cs:var(--amber-s);}
.s-red{--c:var(--red);--cs:var(--red-s);}
.sec-b{color:var(--ink);}
.note{background:var(--amber-s);color:var(--amber);border-radius:12px;padding:9px 14px;font-size:.78rem;line-height:1.7;}
.alert{border-radius:16px;padding:16px 18px;}
.alert.red{background:var(--red-s);border:1px solid var(--red);}
.alert.amber{background:var(--amber-s);border:1px solid #E8C98A;}
.alert p{margin:0 0 6px;line-height:1.8;}
.call{display:inline-block;margin-top:8px;background:var(--red);color:#fff !important;text-decoration:none;padding:9px 18px;border-radius:12px;font-weight:700;font-size:.9rem;}
.searching{display:flex;align-items:center;gap:10px;color:var(--muted);}
.searching i{width:10px;height:10px;border-radius:50%;background:var(--brand);animation:pulse 1.1s ease-in-out infinite;}
@keyframes pulse{0%,100%{opacity:.25;transform:scale(.8);}50%{opacity:1;transform:scale(1.15);}}
@media (prefers-reduced-motion:reduce){.searching i{animation:none;}}
.cur{color:var(--brand);}
/* sources */
.srcbox{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:2px 0 6px;}
.srcbox span{font-size:.74rem;color:var(--muted);font-weight:600;margin-inline-end:2px;}
a.src{font-size:.72rem;padding:3px 10px;border-radius:999px;text-decoration:none;background:var(--surface);color:var(--brand-d) !important;border:1px solid var(--line);max-width:210px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
a.src:hover{border-color:var(--brand);}
/* chat input: force light colours so text is always visible */
[data-testid="stChatInput"],[data-testid="stChatInput"] > div,[data-testid="stChatInput"] div[data-baseweb]{background:var(--surface) !important;}
[data-testid="stChatInput"]{border:1.5px solid var(--line) !important;border-radius:18px;}
[data-testid="stChatInput"]:focus-within{border-color:var(--brand) !important;box-shadow:0 0 0 3px rgba(11,122,102,.14);}
[data-testid="stChatInput"] textarea{background:var(--surface) !important;color:var(--ink) !important;-webkit-text-fill-color:var(--ink) !important;caret-color:var(--brand);font-size:.97rem;border:none !important;outline:none !important;box-shadow:none !important;}
[data-testid="stChatInput"] textarea::placeholder{color:var(--muted) !important;-webkit-text-fill-color:var(--muted) !important;opacity:1;}
[data-testid="stChatInput"] button{background:var(--brand) !important;color:#fff !important;border-radius:12px;}
[data-testid="stChatInput"] button svg{fill:#fff;}
.foot{text-align:center;font-size:.74rem;color:var(--muted);margin-top:18px;}
</style>
""",
    unsafe_allow_html=True,
)

st.session_state.setdefault("chat", [])
st.session_state.setdefault("history", [])
history: list[dict] = st.session_state.history
api_key = get_server_key()

# ---------- Top bar (Clear chat lives here) ----------
with st.container(key="topbar"):
    left, right = st.columns([3, 1.3], vertical_alignment="center")
    with left:
        st.markdown(
            '<div class="brand"><div class="logo">+</div>'
            "<div><b>Dawa Dost</b><small>Dawai ki maloomat, live search se</small></div></div>",
            unsafe_allow_html=True,
        )
    with right:
        if st.button("🗑️ Nai chat", key="clear", use_container_width=True):
            st.session_state.chat = []
            st.session_state.history = []
            st.rerun()

typed = st.chat_input("Dawai ka naam likhein, e.g. Panadol, Risek...")

# ---------- Empty state: hero + quick questions ----------
slot = st.empty()
clicked = None
if not st.session_state.chat and not typed:
    with slot.container():
        st.markdown(
            '<div class="hero"><div class="cap"></div><div class="cap b"></div>'
            "<h2>Kaunsi dawai ke baare mein jaanna hai?</h2>"
            "<p>Brand ya salt ka naam likhein. Jawab live web search se aata hai, sources ke saath.</p>"
            '<div class="trust"><span>🔎 Live search</span><span>🔗 Sources</span>'
            "<span>🇵🇰 Pakistan ke brands</span></div></div>",
            unsafe_allow_html=True,
        )
        with st.container(key="chips"):
            for row in (EXAMPLES[:2], EXAMPLES[2:]):
                cols = st.columns(2)
                for col, (label, q) in zip(cols, row):
                    if col.button(label, key=f"ex_{label}", use_container_width=True):
                        clicked = q
if clicked:
    slot.empty()

# ---------- History ----------
for m in st.session_state.chat:
    render_message(m)

# ---------- New turn ----------
prompt = typed or clicked
if prompt:
    user_msg = {"role": "user", "content": prompt}
    st.session_state.chat.append(user_msg)
    render_message(user_msg)

    sources: dict[str, str] = {}
    kind = "answer"
    if is_emergency(prompt):
        reply, kind = EMERGENCY_MSG, "emergency"
        st.markdown(render_reply(reply, kind), unsafe_allow_html=True)
    elif not api_key:
        reply, kind = (
            "🔑 **API key set nahi hai.** Streamlit secrets ya environment variable "
            "mein SENSENOVA_API_KEY dalein.",
            "error",
        )
        st.markdown(render_reply(reply, kind), unsafe_allow_html=True)
    else:
        placeholder = st.empty()

        def show_status(text: str) -> None:
            placeholder.markdown(
                f'<div class="reply"><div class="plain searching"><i></i>{text}</div></div>',
                unsafe_allow_html=True,
            )

        def on_status(name: str, args: dict) -> None:
            if name == "search_web":
                show_status(f"🔎 Search: {html.escape(str(args.get('query', ''))[:70])}")
            else:
                host = urlparse(str(args.get("url", ""))).netloc
                show_status(f"📄 Page padh rahi hai: {html.escape(host)}")

        show_status("Web par dawai ki maloomat dhoondi ja rahi hai...")
        history.append({"role": "user", "content": prompt})
        try:
            client = OpenAI(api_key=api_key, base_url=BASE_URL, timeout=90, max_retries=1)
            reply, sources = run_agent(client, history, on_status)
            placeholder.markdown(render_reply(reply, kind), unsafe_allow_html=True)
            if sources:
                st.markdown(sources_html(sources), unsafe_allow_html=True)
            history.append({"role": "assistant", "content": reply})
        except Exception as exc:
            history.pop()  # drop the failed user turn
            err = str(exc)
            if "401" in err or "403" in err or "nauthorized" in err:
                head = "**API key sahi nahi ya is par permission nahi.** Key dobara check karein."
                err += f" | Key check: length {len(api_key)}, starts with {api_key[:3]}, ends with {api_key[-2:]}"
            elif "429" in err or "quota" in err.lower() or "rate" in err.lower():
                head = "**Abhi SenseNova ki limit poori ho gayi hai.** Kuch dair baad dobara koshish karein."
            else:
                head = "**Jawab nahi aa saka.** Thori dair baad dobara koshish karein."
            reply, kind = f"{head}\n\nDetail: {err}", "error"
            placeholder.markdown(render_reply(reply, kind), unsafe_allow_html=True)

    st.session_state.chat.append(
        {"role": "assistant", "content": reply, "sources": sources, "kind": kind}
    )

if st.session_state.chat:
    st.markdown(
        '<div class="foot">Dawa Dost sirf maloomat deta hai. Ilaaj ke liye doctor se rujoo karein.</div>',
        unsafe_allow_html=True,
    )