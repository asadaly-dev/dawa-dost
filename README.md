# 💊 Dawa Dost

**A medicine information assistant for Pakistan: ask about any medicine in Urdu, Roman Urdu or English and get a clear answer with sources.**

🔗 **Live app:** https://dawa-dost-hohkvmrzv2eqwtxql3vvwq.streamlit.app/
📂 **Code:** https://github.com/asadaly-dev/dawa-dost

![Home screen](screenshots/1-home.png)

---

## The problem

Many people take medicines without really understanding them. Leaflets are in small English print, a brand name (Panadol, Risek, Augmentin) rarely tells you the active ingredient, and a doctor or pharmacist is not always available to ask. People end up guessing, asking relatives, or reading random websites.

## The solution

Dawa Dost lets anyone type a medicine name in the language they speak and get a short, structured answer: what it is, what it is used for, how it is usually taken, common side effects and key warnings.

Answers are not typed in by hand. The app **searches the web live** for every question, reads the most relevant trusted pages, and shows the **sources** it used, so any medicine can be looked up, not just a fixed list.

## Who it is for

Everyday patients and families in Pakistan, especially people who are more comfortable in Urdu or Roman Urdu than in English medical language.

## Features

- 🔎 **Live web search:** no hardcoded database; any brand or salt can be searched
- 🧾 **Clear answer cards:** Medicine, Uses, How to take, Side effects, Warnings
- 🔗 **Sources shown** under every answer so users can verify the information
- 🗣️ **Urdu, Roman Urdu and English:** replies in the language the user writes in
- 🚨 **Emergency check:** words like chest pain, can't breathe or heavy bleeding show an alert with a one-tap **call 1122** button *before* the AI is used
- ⚠️ **Safety rules:** never diagnoses, never prescribes, never changes doses, and every answer ends with a disclaimer
- 📱 **Mobile-friendly** design, with a quick **New chat** button

## Screenshots

| Home | Answer | Urdu / Roman Urdu |
|---|---|---|
| ![Home](screenshots/1-home.png) | ![Answer](screenshots/2-answer.png) | ![Urdu](screenshots/3-urdu.png) |

| Sources | Emergency alert |
|---|---|
| ![Sources](screenshots/4-sources.png) | ![Emergency](screenshots/5-emergency.png) |

## How it works

1. The user types a question.
2. A rule-based check looks for emergency phrases. If found, the emergency alert is shown immediately.
3. Otherwise the question goes to the SenseNova language model, which can call two tools:
   - `search_web` (DuckDuckGo search)
   - `fetch_page` (reads a trusted page for details)
4. The model writes the answer from what the tools returned, and the app displays it as cards with source links.

## Tech stack

- **Streamlit** (UI and hosting on Streamlit Community Cloud)
- **SenseNova** LLM via the OpenAI-compatible API (`openai` Python library)
- **ddgs** for live web search, **requests** for reading pages
- Python 3.10+

## Run it locally

```bash
git clone https://github.com/YOUR_USERNAME/dawa-dost.git
cd dawa-dost
python -m venv .venv
# Windows: .venv\Scripts\activate     Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Set your API key (never put it in the code):

```powershell
# Windows PowerShell
$env:SENSENOVA_API_KEY="your-sensenova-api-key"
```
```bash
# Mac / Linux
export SENSENOVA_API_KEY="your-sensenova-api-key"
```

Then start the app:

```bash
streamlit run app.py
```

## Deploy on Streamlit Cloud

1. Push this repo to GitHub.
2. On share.streamlit.io choose **Create app**, select the repo, branch `main`, file `app.py`.
3. In **Advanced settings → Secrets** add:
   ```
   SENSENOVA_API_KEY = "your-sensenova-api-key"
   ```
4. Deploy.

## Project structure

```
dawa-dost/
├── app.py             # the whole app (UI, emergency check, search agent)
├── requirements.txt
├── screenshots/
└── README.md
```

## Limitations and safety

- **This is information, not medical advice.** It does not replace a doctor or pharmacist.
- Answers come from an AI model reading web search results, so they can occasionally be incomplete or wrong. That is why sources are always shown.
- The emergency check is a simple keyword list and does not catch every emergency.
- Free web search and API limits can slow the app down or temporarily stop it.

## Future improvements

- Verify medicine names against the official DRAP registered-drug list
- Photo upload: read the name from a medicine strip or box
- Drug interaction checker ("can I take these two together?")
- Voice input and Urdu voice answers

## Team

| Name | Role |
|---|---|
| Asad | Developer: app, UI design, deployment |
| [Name] | [Role, e.g. research, testing, presentation] |
| [Name] | [Role] |
