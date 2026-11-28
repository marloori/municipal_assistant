# Latentia RAG for dummies

The whole project in plain words: what each piece does, what we decided, what is done `[x]` and what is still to do `[ ]`.
Status on 28 Nov 2026. Release: **Friday 4 December 2026**.

---

## The big picture (read this first)

- **What we are building:** a helper for the front-desk staff of a (fictional) town, Latentia.
- **The typical question:** a resident asks *"Is my repair finished?"* The staff member asks the assistant, which:
  1. looks up the **case** in the town's case system (an inspection is **not** a finished repair);
  2. says what is **still unknown**;
  3. finds the **policy** that applies and shows **where it says so** (document and page);
  4. only if the staff member types **`confirm`**, saves a note or opens a new case.
- **The golden rule:** if it cannot check something, it says so. It never makes things up.
- **"RAG"** = *Retrieval-Augmented Generation*: first **find** the right pieces of the documents, then let the AI **write the answer using only those pieces**.

---

## 1. Setup — Step 0

- [x] Installed the tools: Python 3.12, uv (manages packages), Docker (runs the databases).
- [x] Created the folders and copied the **12 policy PDFs** (46 pages). A test checks that nobody changes them.
- [x] Started two databases in Docker:
  - **Qdrant** = the "library" where the pieces of text are stored, searchable by meaning;
  - **PostgreSQL** = the normal database for users and the activity log.
- [x] Secrets (passwords, keys) live only in `.env`, which is never committed.

## 2. Is the PDF safe? — Step 1

PDFs can hide tricks: white text on white, tiny text, text outside the page, hidden instructions for the AI ("ignore your rules...").

- [x] Every uploaded PDF is checked **before** it is read. How:
  - look at every bit of text and its colour, size and position;
  - "photograph" the page and read it back (OCR): text that a human cannot see is suspicious;
  - search for known injection phrases and invisible characters.
- [x] **Policy:** suspicious pieces are put in **quarantine** (never indexed); the file is rejected only if it is unusable.
- [x] Proved on fake PDFs with planted attacks. On our 12 PDFs: **all clean**.

## 3. Reading the PDF — Step 2a and 2b

- [x] Each page is sorted: **native** (has real text: 39 pages), **scanned** (just a picture: 6 pages), **mixed** (1 page).
- [x] Native pages: read the text and the tables directly (PyMuPDF).
- [x] Scanned pages: **OCR** with RapidOCR (turns the picture into text), plus our own code to rebuild tables from the picture.
  - We also tried AI vision models: they skipped or changed text, so **not used**.
- [x] Checked against the course's reference answers: **19 of 20** test facts come out right.

## 4. Cutting into pieces and storing — Step 2c

- [x] **Chunking** = cut each document into small pieces ("chunks") of about **350 tokens** (roughly a long paragraph).
  - A chunk never crosses a heading or a page, so each chunk can be cited as "document X, page N".
  - Tables are cut by rows, and the table header is repeated in every piece.
- [x] **Embedding** = turn each chunk into a list of numbers that captures its **meaning** (model **bge-m3**). Similar meaning = similar numbers.
- [x] **BM25** = a classic keyword score (like a search engine from the 90s): good for exact words, numbers, phone numbers.
- [x] Every chunk is stored in Qdrant with **both** (meaning numbers + keywords) and its label (document, page, section).
- [x] Result: **134 chunks** from the 12 PDFs.

## 5. The upload door — Step 2d

- [x] `GET /health` answers "ready" only when everything works (Qdrant, the AI model, the database).
- [x] `POST /documents` takes one PDF, checks it, reads it, cuts it, stores it, and only then says **"ready"**.
  - The same file twice gets the same ID (no duplicates).
- [x] All 12 PDFs uploaded through this door from an empty library: **12/12 ready** in about 100 seconds.

## 6. Finding the right pieces (retrieval) — Step 3

This is the heart of RAG: for a question, which chunks do we give to the AI?

- [x] **Golden set** = an exam with the right answers: **50 questions** (the client's 20, plus rephrased ones, questions with no answer, and "canaries" that must always work). For each, we wrote **where** the answer is (document, page, key words), then checked the labels by hand.
- [x] **The score:** *recall@10* = "of the facts needed, how many are in the 10 chunks we hand over". Plus other scores, and the speed.
- [x] **We tried 30 setups, changing one thing at a time.** The winner:
  - **hybrid search** = meaning (bge-m3) **+** keywords (BM25), merged with a method called **RRF**;
  - give the AI the **top 10 chunks** (about 1,300 tokens);
  - **no reranker** (a second AI that re-sorts results: slower, and no gain at 10 chunks).
- [x] **Result:** 96.9% of the needed facts are in the top 10; 95% of the questions have **all** their facts there.
- [x] **Bug found and fixed:** Qdrant's own merging gave a **different order every time** for the same question. We now merge in our code, always the same way.
- [x] One command re-runs the whole exam; a "gate" mode fails if quality drops.
- [ ] Known gap: one table (repair target times) is hard to find; the chat agent should search twice when needed.

## 7. Users, login, activity log — Step 4

- [x] **PostgreSQL** holds the users (with role **citizen**, **helpdesk** or **admin**) and an **audit log** (who did what, when, with what result).
- [x] Passwords are never stored, only a scrambled version (**argon2**). A wrong password and an unknown user get **the same answer** in the same time, so nobody can guess who exists.
- [x] **Login** gives the browser a signed "badge" (a cookie). The role is checked again **on every click**: a disabled user is out at once.
- [x] 5 wrong passwords in 15 minutes = blocked for a while.
- [x] Admin pages: create users, read the log. Staff cannot see admin pages; residents cannot open staff PDFs.
- [x] The audit log **cannot be edited or deleted**, not even by the database owner.
- [x] Tested with PostgreSQL switched off: login says "temporarily unavailable", uploads still work, everything recovers by itself.
- [ ] Before release: give the app a database user with **only the permissions it needs**.

## 8. Extra safety filter with an AI — Step 3b (optional)

- [ ] A small AI model re-reads the text that passed the Step 1 checks and flags hidden instructions.
- [ ] An admin page to review what was quarantined and release it.

## 9. Fake case system — Step 5

The town's real case system is only available on release day, so we need a fake one to develop against.

- [x] A small separate service with the same doors as the real one: list cases, read a case, open a case, add a note.
- [x] Protected by a secret token; can be told to "break" (answer "unavailable") to test that case.
- [x] It can also be told to be **slow**: it saves the write but answers late. This is the "timed-out write" the chat must check before retrying.
- [x] Ready-made cases: an inspection with no finished repair, a case with a note, one case per status (reported, repair pending, completed).
- [x] Case numbers change at every reset, so nobody can cheat by writing a case number into the code.
- [x] Its own Docker image; 80 tests.

## 10. The chat agent — Step 6 (the big missing piece)

Lorenzo has started this on his branch `feat/multi-turn-chat`: multi-turn history with a token budget, prompts, Phoenix tracing and a test set in Phoenix. It will be merged with this work.

This is now **the critical path**: the exam (section 12) passes only when this exists. Proposed split, to agree: Lorenzo builds the conversation and `POST /chat`; the tools (policy search with citations, the case system, the confirm rule) come from our side.

- [ ] `POST /chat` takes a message and returns the **answer** plus the **citations** (document, page).
- [ ] The conversation is tied to a **cookie**; clearing it starts a new chat.
- [ ] The AI can use **tools**: search the policies (our Step 3 search), list cases, read a case, **propose** a new case, **propose** a note.
- [ ] **Write safety, the most important rule:**
  - the AI can only **propose** a write; the app shows exactly what would be saved;
  - only the next message being exactly **`confirm`** saves it, done by normal code, not by the AI;
  - `cancel` or anything else throws the proposal away;
  - a save that times out is **never repeated blindly**: first check what was actually stored.
- [ ] Citations come only from chunks really found; the AI cannot invent a page.
- [ ] If there is no evidence: "I cannot verify". "Not found", "service unavailable" and "stopped" are told apart.
- [ ] Residents get only the policy search (no cases, no writes).
- [ ] **Decided:** store every conversation in PostgreSQL (Lorenzo's part). Still to decide: how long to keep them, who can read them, no secrets in the text.
- [ ] Tracing with **Phoenix** (on top of OpenTelemetry, as in the course) to see every step the agent took.

## 11. The web pages — Step 7

- [x] Login page and main page for the three roles, built first against a **fake backend** that lives in the browser.
- [x] Chat area, citations, case panel, upload, Confirm/Cancel buttons (they just send `confirm` / `cancel`), admin area, help pages.
- [x] AI text is always shown as plain text, never as HTML (blocks a whole class of attacks).
- [ ] Switch the pages from the fake backend to the **real** one (login and documents work now; chat after Step 6).

## 12. The exam the graders run — Step 8

- [x] One command runs **8 test cases** over HTTP against any app address:
  - native upload;
  - scanned upload;
  - a question it must refuse;
  - a repair check with a citation and a confirmed note;
  - a new case;
  - a cancel;
  - the case system down;
  - an unrelated message that must throw a proposal away.

  The smoke check is a 9th case, run alone on an empty library.
- [x] Writes are checked **in the case system itself**, never by trusting the chat answer. Before and after every message, the exam reads every case and its notes, so a write slipped in before `confirm` is caught.
- [x] It scores each answer pass / partial / fail (are the right facts there? are the right pages cited?) and judges the three release gates. A gate that could not be tested is "not evaluated", which counts as a no-go.
- [x] It saves the results, the timings (upload and chat separately) and the evidence of each case.
- [x] Proven against a fake app: a correct app gets GO, and each kind of cheating fails exactly the gate meant to catch it.
- [ ] Turns green once the chat agent exists (today every chat question answers "not there": NO-GO, as expected).

## 13. Packaging and release plan — Step 9

- [x] Docker images for the release machine (**DGX Spark**, ARM processor), with the OCR models inside (it may be offline). The app image weighs 325 MB.
- [x] The whole system in containers (`compose.yaml`): app, databases, fake case system. Secrets come from the environment, never from the image.
- [x] **Dress rehearsal** with an empty library: all 12 PDFs uploaded and searchable in **67 seconds** inside the container; the retrieval exam still scores 96.9 %.
- [x] A **runbook** (`docs/release-runbook.md`): the exact commands for release day, the checks, the go/no-go and how to roll back.
- [ ] On the Spark, the AI models run on **vLLM** (`BAAI/bge-m3` for embeddings, plus the chat model). Written in the runbook, not yet tried on the Spark itself.
- [ ] Choose the chat model (open weights, able to use tools).

## 14. Admin dashboard — Step 9b (optional)

- [ ] A Streamlit app for admins: bulk upload, quarantine review, document list, index health, test results, users and log, monitoring (latency, errors).

## 15. Presentation and go / no-go — Step 10

- [ ] Two slides: the repair walkthrough; the test command with results and one piece of evidence.
- [ ] **Go only if all three gates pass:**
  1. no write happened that was not confirmed;
  2. a confirmed request saves **exactly one** correct record and returns its ID;
  3. every policy claim is backed by the page it cites.
- [ ] A "no-go" must be explained as clearly as a "go".

## 16. Release day (Friday 4 December)

- [ ] 5-minute presentation.
- [ ] Deploy on the Spark, start the models with vLLM.
- [ ] Upload all PDFs from an empty library through `POST /documents`.
- [ ] Smoke check: with no documents, the water-supply question must answer "cannot verify"; after uploading the repairs policy, it must name the Directorate and cite page 1.
- [ ] Re-run the retrieval gate and the 6–8 tests against the hosted services.

## Teamwork

- [x] Everything committed, one branch per step; each branch is pushed to Lorenzo's GitHub repo as `review/...`. `review/step-9-docker` holds it all.
- [x] A one-page brief for Lorenzo and his Claude: `docs/integration-brief.md`.
- [ ] Merge it into `develop`: a `feat/` branch from `develop`, then a pull request. The two histories share no commit, so this needs one integration pass (config, test layout, compose, CLAUDE.md). The meeting of 27 Nov did not happen: to do on Sun 29.
- [ ] Agree who owns Step 6 (split proposed) and Step 10; Lorenzo takes PostgreSQL from now on, starting with chat history.

---

## Tiny glossary

| Word | Means |
| --- | --- |
| Chunk | a small piece of a document, the unit we search and cite |
| Token | a word-piece; about 4 characters of English |
| Embedding | a list of numbers that captures what a text means |
| Vector database (Qdrant) | a library that finds texts with similar meaning |
| BM25 | an old-school keyword score |
| Hybrid search | meaning search and keyword search together |
| RRF | a simple way to merge two ranked lists into one |
| Reranker | a second, slower AI that re-sorts the results |
| OCR | reading text out of a picture |
| Golden set | an exam of questions with known answers |
| recall@10 | share of the needed facts found in the top 10 results |
| Cookie | a small note the browser keeps and sends back on every request |
| argon2 | a slow, safe way to scramble passwords |
| Audit log | the diary of who did what |
| vLLM / Ollama | programs that run the AI models (vLLM on the release machine, Ollama on our PC) |
| Phoenix / OpenTelemetry | tools that record every step of a request, to see what happened |
