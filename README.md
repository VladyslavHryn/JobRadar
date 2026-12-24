# JobRadar

**English** · [Українська](README.uk.md)

Finds remote junior IT jobs open to people in Ukraine and sends applications in your name. Runs on your own computer: your profile, CV and history stay with you.

*Screenshots show made-up demo data.*

![Today screen](docs/today.en.png)

## What it does

- Watches the career pages of tens of thousands of companies, plus job boards.
- Drops what does not fit: office and hybrid roles, other countries, senior titles, heavy experience requirements.
- An AI checks every remaining job, picks a CV and writes form answers using only your facts.
- Fills in and submits application forms. Captchas, email codes and new questions are handed to you.
- Sorts your queue best first and prepares letters ahead, so a manual application takes two clicks.
- Reads replies in Gmail and drafts emails. An email is sent only when you press the button.
- Panel in English, Ukrainian and Russian, with Telegram notifications.

![My queue](docs/queue.en.png)

## Requirements

- Windows 10 or 11.
- [Python](https://www.python.org/downloads/) 3.12 or newer (tick **Add python.exe to PATH** during setup).
- One AI of your choice: ChatGPT, Claude or Gemini (see below). Without AI nothing is sent automatically.
- Your CV in English as a PDF.

## Installation

1. Press **Code → Download ZIP** on this page and unpack it into a normal folder.
2. Double-click `install.bat` and wait until it finishes. A **JobRadar** shortcut appears on the desktop.
3. Connect one AI, then choose it in **Profile → AI**:

   - **ChatGPT:** install [Node.js](https://nodejs.org/), then in Command Prompt:

     ```
     npm install -g @openai/codex
     codex login
     ```

   - **Claude:** sign in to [Claude Code](https://claude.com/claude-code) with `/login`, or put `ANTHROPIC_API_KEY=your_key` into `.env`.
   - **Gemini:** get a key at [Google AI Studio](https://aistudio.google.com/apikey) and put `GEMINI_API_KEY=your_key` into `.env`.

4. Open **JobRadar**. Keep the black window open: it is the app. Choose the language at the top right.

## Set up your profile

Open **Profile** and fill in:

- **Contacts, education, experience, English level, skills.**
- **What job you want**, for example `QA or technical support roles`. Empty means any junior IT job.
- **Terms:** minimum monthly pay (empty means the app asks for 1000 USD) and when you can start.
- **CV:** `dev.pdf` is required. `backend.pdf`, `frontend.pdf`, `support.pdf`, `qa.pdf`, `data.pdf`, `ai.pdf`, `seo.pdf`, `web.pdf`, `content.pdf`, `linkbuilding.pdf`, `marketing.pdf`, `automation.pdf`, `gamedev.pdf` are optional and picked by job title.
- **Facts about me:** the AI writes only from this text and your CV. Template:

```
# Facts
## Person
- Name Surname, city, Ukraine. English B1.
- 3rd-year student of ... at ... (2024-2028).
## Work
- Where, role, since when, what you did. No experience: say so.
## Projects
- Name: what it does, what it is built with, what you did yourself.
## Skills
- Python, SQL, ...
## Never claim
- Things that must not be written: experience or a degree you do not have.
```

Press **Save profile**, go to **Today** and press **Find and apply**.

## Choose your filters

On the first start the main screen asks which jobs you want; you can change it any time in **Profile → Filters**:

- **Fields:** IT (development, QA, support, data, SEO, AI automation, WordPress, no-code, game development, SaaS support), content, link building, PPC, virtual assistant, electronics and radio, economics and finance, marketing, design, operations.
- **Your own job titles**, for example `radio engineer, economist`.
- **Level:** explicit junior only, also jobs with no stated level, or also up to 2 years of experience.
- **Cities** where office or hybrid work is fine (empty means remote only).
- Words that exclude a job, jobs that ask for C1 English, maximum age of a posting.
- Companies you never want to apply to.
- **Every built-in rule can be switched off:** senior titles, experience, office, other countries, languages and so on.
- **Your own rules:** exclude, require or always take by words or a `/regular expression/` in the title, text, company or location.
- **Wishes in plain words** for the AI, and a lenient mode.
- **Preview** how many jobs would pass before saving.

Your main CV is uploaded as `dev.pdf`, whatever your profession. Outside IT expect far fewer matches: the sources are international company career pages and remote job boards, not Ukrainian job sites.

## Djinni and Himalayas (optional)

In **Profile → Official platform access** connect Djinni and Himalayas: their own page opens and you grant access, the app never sees your password.

- **Djinni:** jobs are read from Djinni's public feeds even without connecting. Once connected, its official MCP server is searched too, and the app drafts the letter and screening answers; you read them and press Send.
- **Himalayas:** direct links to employers' application forms.

## Gmail (optional)

Lets the app see employers' replies and help you answer.

1. Create a project in [Google Cloud Console](https://console.cloud.google.com/).
2. Enable the [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com).
3. On the OAuth consent screen choose External and add your address to Test users.
4. Under Credentials create an OAuth client of type **Desktop app** and download the JSON.
5. In the panel: Profile → Gmail → pick that file → **Connect Gmail**.

While the Google app is in Testing mode, you will have to reconnect about once a week.

## Telegram (optional)

1. Send `/newbot` to [@BotFather](https://t.me/BotFather) and copy the token.
2. Open `.env` in the app folder with Notepad and add `TELEGRAM_BOT_TOKEN=your_token`.
3. Send `/start` to your bot, run `telegram-setup.bat`, restart the app.

Never share the token or the `.env` file.

## Daily use

- **Today:** one button does everything.
- **My queue:** employers' questions, captchas, email codes. Each question is answered once.
- **Sites with your account** (LinkedIn, Indeed, Djinni, DOU, Work.ua, robota.ua, Himalayas, Wellfound): sign in once in the app window from **Profile**; the app never sees your password and clicks nothing on those sites by itself.
- **Applications** and **Statistics:** what was sent and who replied.

## Please note

- **Applications go out under your name and you are responsible for them.** Read what is being sent during the first days, and keep only the truth in your profile.
- The app does not bypass captchas or "are you human" checks.
- Filters are tuned for juniors from Ukraine looking for remote work. Other cases need code changes.
- After setup, never upload your folder anywhere: it holds your data (`jobradar.db`, `cv/`, `data/`, `.env`).
- This is a homemade tool with no warranty.

Third-party work and licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
