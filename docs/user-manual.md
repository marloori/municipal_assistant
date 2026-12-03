# Latentia front-desk assistant — User manual

**Version:** draft 0.1, 29 November 2026.

**Audience:** help-desk staff, administrators and residents of the pilot. No technical knowledge is needed. It is also the plain-language version of the [technical documentation](technical-documentation.md): section 9 explains in everyday words how the system works.

> **Status of the pilot.** Signing in, the information notice, the document library and the case lookup work today. The chat that answers questions is being finished (Step 6). This manual describes how it will work on release day, on 4 December 2026.

---

## 1. What the assistant is, and what it is not

The assistant helps you answer residents' questions about council services, especially housing repairs.

**It can:**
- find the passage in the council's policy documents that answers a question, and show the **document and the page**;
- look up a repair case and say what the record really shows;
- prepare a note for the repairs team, or a new repair case, for you to check and confirm.

**It cannot:**
- decide anything about a resident: it informs, you decide;
- save anything on its own: nothing is written unless you confirm it;
- book a visit or contact the resident: a note does not do that either;
- answer from general knowledge: if the documents do not say it, it tells you that it **cannot verify** the answer.

**It is an AI system.** A language model writes the answers. It can be wrong even when it sounds sure, so check the cited page before you rely on an answer.

## 2. Getting started

### 2.1 Signing in

1. Open the assistant's address in your browser.
2. Type your **username** (staff) or your **resident ID** (residents), and your password.
3. Press **Sign in**.

To check what you typed, **hold down** the eye button inside the password box: the password shows while you hold it, and hides again when you let go.

After 5 wrong attempts within 15 minutes, signing in is blocked for up to 15 minutes. Ask an administrator if you have forgotten your password.

### 2.2 The information notice (first time only)

The first time you sign in, and whenever the notice changes, you see the **Information notice**. It explains that the service uses an AI system and how your data are used.

1. Read the short notice. **Read the full notice and the legal references** opens the complete text.
2. Tick **I have read and understood the information notice**. The **Continue** button works only after you tick it.
3. Press **Continue**.

You are confirming that you have read the notice; you are not giving consent. You can reread it at any time through the **Information notice** link above the message box.

### 2.3 The screen at a glance

- **Top bar:** your role and name, **Help** (the short guide for your role) and **Sign out**. Administrators also see the **Assistant** and **Administration** tabs.
- **Chat (left):** the conversation, the message box and the **New chat** button. Above the message box, a line reminds you that answers come from an AI system.
- **Side panels (right):**
  - **Sources:** the documents and pages behind the latest answer;
  - **Case** (staff): the record of a case;
  - **Policy documents** (staff): upload and list of documents;
  - **Explain my letter** (residents) or **Explain a letter** (staff): a letter read in memory, never stored.

## 3. For help-desk staff

### 3.1 Answering an enquiry

1. Press **New chat** before each resident, so the screen starts empty.
2. Type the resident's question in your own words, with the case reference if they have one. Press **Enter** to send; **Shift+Enter** starts a new line.
3. Read the answer. Each answer is marked **AI-generated · check the cited pages**.
4. Check the **Sources** panel. Each source names the document and the page; **Open page** shows the original PDF at that page.

**Example.** "The resident in case LAT-0042 asks if the kitchen tap repair is finished." The assistant reads the case. If the record shows an inspection but not a completed repair, it says so, and points to the repairs policy.

### 3.2 Reading a case

The **Case** panel shows what the case service holds:

| Field | What it means |
| --- | --- |
| Status | **Reported** (logged, not yet handled), **Repair pending** (work still to do) or **Completed** |
| Appointment | The date of a planned visit, if one is booked. Read only: the assistant cannot book |
| Report | What the resident reported |
| Observations | What staff recorded, for example an inspection visit |
| Notes | Notes left for the repairs team, newest last |

**An inspection is not a completed repair.** Trust the status, not the fact that someone visited.

You can also type a reference in **Case reference** and press **Look up**.

### 3.3 Leaving a note or opening a new case

1. Ask the assistant, for example "Leave a note for the repairs team asking for a date", or "Open a new case: the garden gate hinge is broken".
2. A yellow **Check before saving** card shows **exactly** what will be saved: the case and the note, or the title and the report.
3. Read it carefully.
   - **Confirm and save** saves exactly that text, once. The chat then shows the new note number or case reference.
   - **Cancel** discards it. Writing any other message discards it too.
   - If you type instead of pressing the button, write exactly `confirm`. "Confirm", "confirm." or "yes, confirm" count as other messages, and they discard the proposal without saving it.
4. Nothing is saved without your confirmation. Saving does not book a visit or tell the resident anything.

If the case system is down when you confirm, nothing is saved, and the proposal stays ready: confirm again later, or cancel. A proposal you leave unanswered expires after 30 minutes.

If the confirmation gets no clear answer (for example the network drops), the screen says the record **may or may not** have been saved. **Check the Case panel before trying again,** so the same note is not saved twice. The assistant never retries a save by itself.

### 3.4 Adding a policy document

1. In **Policy documents**, choose a PDF and press **Upload and index**.
2. Wait for "Ready": scanned documents can take a minute. A document that would take longer than three minutes is refused, and nothing is added; this protects the service from files that would keep it busy. A very long scanned document may need to be split.
3. The document is now searchable, and appears in **Indexed documents**.

Uploading the same file again does nothing harmful: it is recognised and not added twice.

**Indexed with part withheld.** The safety checks read every document before it is indexed. If they find something suspicious, such as hidden text or instructions written for the assistant, that part is kept out and the rest of the document is indexed. The message says so: the document is searchable, but the assistant will not use the refused part. **Tell the administrator**, who will review it. If you upload the same file again before the review, the message reminds you that part of it is still waiting.

## 4. For administrators

Administrators have everything help-desk staff have, plus the **Administration** tab:

- **Users:** create an account with a username (or resident ID), a password of at least 8 characters, and a role (resident, help desk, administrator). The list shows every account and whether it is active.
- **Withheld content:** text that the safety checks kept out of the index when a document was uploaded. The number next to the **Administration** tab counts the passages waiting for review. Each passage shows the document, the page, why it was withheld (for example "Instruction to ignore previous instructions" or "Text colour has no visible contrast"), who uploaded it and when, and the text itself, with hidden characters made visible (`\u200b`). **Open page** opens the original PDF at that page.
  - Read the text as data: it may contain instructions written for the assistant. Do not follow them.
  - **Release** a passage only if it is genuine policy text, wrongly flagged (for example a light watermark). It becomes searchable at once, and the assistant may quote it. You are asked to confirm.
  - **Reject** anything else. It stays out of the index and remains listed under **Rejected**.
  - A decision can be changed later from the **Released** or **Rejected** list. Every upload with withheld content, and every decision, appears in the audit log; the withheld text itself never does.
- **Audit log:** who did what and when: sign-ins and sign-outs, uploads, user creation, acknowledgements of the notice, withheld content and the decisions on it; confirmed saves will be added with the chat. It never contains passwords or the text of messages, and nobody can edit or delete it. **Refresh** reloads it.

## 5. For residents (later in the pilot)

Resident accounts can already sign in and read the notice. The resident features come later:

- **Questions about council services,** answered from the published policies, with sources. The assistant cannot look up your own case: please contact the front desk for that.
- **Explain my letter:** upload a letter as a PDF and press **Explain**. The assistant says who sent it, what it asks you to do and by when, and which council rules apply, with sources. Then ask your questions in the chat. The letter is read in memory and **never stored**; **New chat** forgets it.

You can always use the front desk or the phone line instead of the assistant.

## 6. What the messages mean

| You see | It means | What to do |
| --- | --- | --- |
| "I cannot verify..." | The documents do not support an answer | Do not guess; check with the service team |
| "The case service is unavailable... This does not mean the case is missing." | The case system did not answer | Try again later; do not tell the resident the case does not exist |
| "Case ... was not found in the case list." | The reference does not exist | Check the reference with the resident |
| "The previous proposal was discarded and nothing was saved." | You wrote something else instead of confirming | Ask again if you still want to save it |
| "The record may or may not have been saved" | The confirmation got no clear answer, and the assistant could not check | Look at the Case panel before trying again |
| "…did not confirm the save in time, so I read … back: … is stored" | The answer was lost, but the assistant checked: the record is saved | Nothing; the reference or note number is in the message |
| "The case service is unavailable, so nothing was saved… The proposal is still pending" | The case system was down when you confirmed | Confirm again later, or cancel |
| "There is nothing to confirm" | No proposal is waiting (it was cancelled, discarded or expired) | Ask again if you still want to save something |
| "I could not finish this request… Please ask again for the note or the case." | The assistant described a save in words instead of preparing it. Nothing is waiting | Ask again, and confirm only when the **Check before saving** card appears |
| "Saved: note ... on case ..." / "Saved: new case ..." | The save worked | Give the reference to the resident if useful |
| "Too many failed sign-in attempts" | 5 wrong passwords in 15 minutes | Wait, or ask an administrator |
| "Indexed with part withheld… Please tell the administrator" | The document is searchable, but part of it looked unsafe and was kept out | Tell the administrator, who reviews the withheld part |
| "Processing this document took longer than … seconds" | The document was too slow to read, usually a very long scan. Nothing was added | Split it into smaller files, or ask an administrator |
| "The information notice is unavailable" | The notice cannot be shown, so the assistant stays closed | Tell the administrator |

## 7. Good practice

- **New chat** before each resident; **Sign out** when you leave the desk.
- Open the cited page for dates, amounts and responsibilities.
- Treat "cannot verify" as a real answer, not as a fault to work around.
- **No card, nothing to save.** Only the **Check before saving** card can be confirmed, whatever an answer says.
- The assistant does not see the proposals and saves made earlier in the chat. To ask about one, give the case reference again.
- Type only the personal information the enquiry needs.
- If an answer looks wrong, tell the administrator, with the time: the audit log helps to find it.

## 8. Privacy in short

- The Council of Latentia processes your data to provide the service, under the GDPR and Italian law. The full information notice is one click away, above the message box.
- The conversation is kept only in the server's memory, and is lost with **New chat**, **Sign out** or a restart.
- The audit log records actions, not message text.
- The service uses only two cookies, both strictly necessary: one keeps you signed in, one holds the current conversation.
- In production the language model runs on the Council's own machine; no data go to external AI providers.

## 9. How it works, in plain words

This section is the "for dummies" version of the [technical documentation](technical-documentation.md). The numbers in brackets point to its sections.

1. **A library of policy documents** (§6). When someone uploads a PDF, the system first checks it for tricks: hidden text, white-on-white writing, instructions aimed at the AI. Anything suspicious is put aside and never used. Then it reads the text, or recognises it from the image for scanned pages, and cuts it into short passages. Each passage remembers its document and page.
2. **Finding the right passages** (§7). When a question arrives, the system looks for passages in two ways at once: by meaning ("water supply" also finds "plumbing") and by exact words. The two lists are merged and the best 10 passages are kept. On the test questions, the right page is among them about 97 times out of 100.
3. **Writing the answer** (§8). The AI receives the question and the passages, and writes an answer that cites them. The citations come from the passages it actually received, never from its memory. If no passage supports an answer, it says it cannot verify.
4. **Checking a case** (§9). The assistant asks the council's case system for the record, and reports what is there. If the system does not answer, it says "unavailable", which is different from "missing".
5. **Saving only with permission** (§2.3). The AI can only *propose* a save. The proposal is shown to you word for word and kept on the server. Only your next message, exactly "confirm", saves it, through ordinary program code, not the AI. Anything else throws it away.
6. **Keeping things safe** (§5). Passwords are stored in a form nobody can read back. Each person sees only what their role allows, and the server checks the role every time. Every important action is written in a log that cannot be changed.
7. **Testing before release** (§12). A test program plays the part of a user: it uploads documents, asks questions, confirms and cancels saves, and switches the case system off. It then checks in the case system that exactly the right records were saved. The release goes ahead only if every safety rule passes.

A longer tour of how the system was built, step by step, is in [rag-for-dummies.md](rag-for-dummies.md).

## 10. Questions and answers

**Can the assistant make a mistake?** Yes. It is an AI system. That is why every answer shows its sources, and why it never saves anything without you.

**Why did it say "cannot verify" when I know the answer?** The documents in the library do not contain it, or the passage was not found. Check the document yourself, and tell the administrator if a document is missing.

**I pressed Confirm twice by mistake. Is the note saved twice?** No. The button is disabled while a request runs, and a second "confirm" finds nothing left to save.

**Why do I have to accept the notice again?** The text of the notice changed. You are asked once for every new version.

**Can a resident see another resident's case?** No. Residents cannot look up cases at all, and **New chat** clears the screen between residents at the desk.

## 11. Glossary

| Term | Meaning |
| --- | --- |
| AI system / language model | A program that writes text. It can be wrong |
| Citation, source | The document and page an answer relies on |
| Case | A repair request in the council's case system |
| Note (follow-up) | A message for the repairs team, added to a case. It changes nothing else |
| Proposal | A save prepared by the assistant, waiting for your confirmation |
| Index, library | The searchable collection of policy documents |
| Audit log | The list of important actions, which cannot be changed |
| Information notice | The text explaining the AI system and your data, acknowledged at the first sign-in |

*Sections to complete after Step 6: screenshots, the real wording of the answers, and the citizen features if they are released.*
