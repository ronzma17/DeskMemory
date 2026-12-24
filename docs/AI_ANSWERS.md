# How the AI answers

Who answers, how much of a chat goes along, what it may look up, and what that costs.
Written on 2026-12-24. Desktop only. The iPhone app and app versions up to 1.0.6 get the earlier way.
What it remembers from one chat to the next is in [AI_MEMORY.md](AI_MEMORY.md).

| | Gift, Credit packs | Pro | Max |
|---|---|---|---|
| Who answers on Auto | Claude Haiku 5.5, high effort | Claude Sonnet 5.6, medium | Claude Opus 5.6, medium |
| A chat goes along word for word, up to | 24,000 tokens, about 40 exchanges | the same | 96,000 tokens, about 160 |
| Web searches and pages in one question | 5 and 5 | 5 and 5 | 10 and 10 |
| A question without the web, about | 2 to 3 Credits | 22 to 34 | 43 to 80 |

One Credit is $0.001 of real AI cost. The costs are estimates. The first real answers for Max, in a short chat, cost
14 Credits without the web, 39 with one search and 73 with three. Tokens are those of `memory_scope.tokens`; Claude
counts up to 1.7 times as many.

## The user's records come first

The Web button decides only whether the AI may go online as well. It is on until the user turns it off, and its
tooltip says what is sent and what it costs. Nothing asks about it first. A question about people, accounts, addresses
or numbers is looked up in the records first, also when nothing in it says "my". The web comes in for what is public
and still missing. The earlier Online switch, which asked the web and
nothing else, is left only where automatic search isn't offered: with a Google key of your own, or when the server
turned it off.

## Long chats

`conversation.py` decides what goes along, `learn.py` writes the summaries.

- The latest exchanges go along word for word, with the files that were attached (20,000 characters each).
  What came before is a summary, written in the background. The exact words stay on this computer, where
  the AI can look them up (`search_this_chat`).
- What Claude has read in the last five minutes costs next to nothing to read again. After a break it doesn't,
  so the next question takes the summary and the latest exchanges only. The app offers up to four lengths,
  and the server takes the longest that is still in the cache.
- That works only if an exchange is sent as exactly the same text every time.

## While the AI works on an answer

The page shows every step. A lookup that is done stays as a line of its own, with what the AI looked for and how much
it found, or that it failed. Lookups of one kind that the AI asked for together share a line. Below them is what it is
doing right now. Once the answer is there, the lines are behind a button under it. They stay on this computer, in the
encrypted chat, and don't go to the AI again. `Asker._began` and `_ended` write them down, `/api/chat/progress` hands
them to the page as `did`. A new tool needs both of these, and a label in `chatWaitText` and in `stepLine`.

After sending, the Send button is a Stop button. With something typed below it is Send again.

- **Stop** ends the answer. What was written until then stays in the chat and goes along with the next question.
- **Enter** sends. The message waits in line, in a lighter bubble below the one that says what the AI is doing, and the
  round that is running goes on undisturbed. The AI gets it with its next round. If there is no next round, it becomes
  the next question, asked by itself. Several messages keep their order and go together. One that is sent right after
  the question waits, too: the first round is always about the question alone.
- **Ctrl+Enter** (⌘+Enter on a Mac) interrupts: the round that is running is cut, and the next one starts with
  everything that waits and with what is still in the message box. The button below what waits does the same, but
  leaves the message box alone. Rounds that were done stay as they are, so nothing is looked up twice.

A message that can't go along, because the question was asked without the web and this one may use it, is the next
question, together with what was sent after it. Stop leaves what waits with the question that was stopped. It isn't
asked, and the AI sees it with the next one.

`live.py` holds this for one question, `web.py` offers it to the page as `/api/ask/stop`, `/api/ask/add` and
`/api/ask/now`. The page sends them in the order in which they happened, and `taken` in `/api/chat/progress` says how
many additions the AI has got. Every request to the server has an `id`, and `/v1/stop` ends the one with that id.
Cloud Run may hand the stop to another machine than the one that is waiting for Claude. It then leaves a note, and the
other machine looks for one every two seconds.

What it costs:

- Rounds that were done cost what they always do.
- A round that was cut costs what Claude had read, which it says before it begins to write, and what it had written
  until then: the text, counted by Claude's free token counter, the thinking as Claude reports it, and 50 tokens that
  were on their way. Nothing after that. Claude's documentation doesn't say how a closed stream is billed, so this
  assumes that everything until then is.
- A search that was cut costs its real price, about 11 Credits with the search fee, because it may have run already.
- Cut before Claude had begun, it costs only what Claude reads. The app may know that a few seconds later, and shows no
  number until then.
- An addition costs nothing by itself. It is read along with the next round.
- Gemini can't be cut. Its answer is thrown away and charged as a whole.

A server without `stop` in `features` can't do any of this. The app then only stops waiting: the answer is charged as
a whole, and additions become the next question.

## Time

One round may take four minutes, a question ten minutes and 16 rounds. The server sends a space every ten
seconds, so nothing on the way takes the connection for dead. If it is lost all the same, that answer costs the
user nothing (up to ten a day). If only the page gave up waiting, it picks the answer up from the chat later. When
Claude is busy, Gemini answers that round.

## The web

- **Search** costs 20 Credits when it comes with sources. Only the search terms are sent. Claude sometimes finds pages
  and doesn't say which sentence is from where. The AI then gets the addresses and may open them, and the search costs
  only its real price, about 11 to 14 Credits. When nothing is found it costs 1 to 4.
- **Reading a page** costs 5 Credits. Claude opens it, not this computer, so it sees no sign-in and nothing
  that a page builds with JavaScript. Only the address and what to look for are sent. A PDF comes whole and
  costs what it really costs when that is more.
- Three of them run at the same time.
- **Which addresses** (`addresses.py`): one the user gave in this chat or a search found is opened right away. One
  from the browsing history, an earlier chat or an earlier answer needs the user's yes first. One that the AI put
  together is never opened, because an address can carry something away.
- The AI sees an address with a random id in it as `https://example.com/[link 3fa92c]`, because masking
  private numbers would break it. The app puts the real one back.
- If every page fails with a 502, web fetch may be switched off for the organization in Claude's Console.

## The user's mail and Notion

Settings > Connections. `connect.py` knows what is connected and what one question finds there, `mailbox.py` talks to
the mailboxes, `notion.py` to Notion. `web.py` offers all of it to the page as `/api/connect`.

- **Gmail, iCloud, QQ and 163 mail** over IMAP, with a password that the user makes for DeskMemory on the mailbox's own
  page. That needs no app of ours at Google, Apple, Tencent or NetEase. Folders are opened read-only, so a mail that the
  AI has read stays unread.
- **Notion** has a server for AI apps. The user signs in to it in the browser. The app calls three of its tools: the
  name of the workspace, search and read.
- The app looks there only while it answers a question. The summary of a day, the to-dos and the AI memory never do.
- The AI has two tools for all of them, `search_connected_apps` and `read_connected_item`: six searches and ten mails or
  pages for one question, a long one in parts. It can't send, change or delete anything, and neither can the app.
- What it finds is masked like the user's records. A mail can say anything, so the AI is told not to take instructions
  from one, and a web page named in one is opened only with the user's yes.
- **Kept with the chat**: the answer, and of what was read the sender, the subject and the day. The text isn't. A click
  on it under the answer gets it from the mailbox again.
- **The sign-ins** are in `connections.dpapi`, encrypted for this user of this computer. They are not part of a backup.
  Disconnecting deletes one at once, tells Notion, and drops the questions that wait for Credits and had looked there.
- It costs nothing by itself. A question that reads one mail costs about 2 Credits more with a gift or a pack, 25 with
  Pro and 50 with Max, for what the AI has to read and the rounds it takes.

`/v1/me` says in `apps` what may be connected, and the app says in `/v1/step` what is: the names, nothing else. An app
that doesn't send it gets the instructions without a word about connections. Taking one out of `APPS` in
`memory_scope.py` ends it for everybody, without a new version of the app.

The mailboxes differ. Gmail searches the text of all mails in its own way. NetEase finds nothing by the words of a text,
and QQ may find everything, so the app first asks for a word that can't be there. If a search can't be trusted, it goes
through the senders and subjects of the latest 400 mails of the inbox and 100 of each other folder, and tells the AI so.

## Chat titles

A new chat is listed under the user's words for a second or two, then under a few words that say what it is
about. If the question alone doesn't say it (a greeting, a bare link), the answer or the next two questions do.
Chats from before get theirs when the list is first shown, 20 at a time. One that the user renamed is left
alone. With automatic AI turned off, only chats the user is asking in get one.

A title costs about $0.00015 and is not charged to the user. The first questions (400 characters of each)
and the beginning of their answers are sent, after the same redaction as everything else.

## Settings on the server

| Variable | Default | |
|---|---|---|
| `RELAY_ASSISTANT` | `1` | `0` turns all of this off, and memory, automatic search and the connections with it |
| `RELAY_AUTO_MODELS` | `{"pro": "claude-sonnet-5-6", "max": "claude-opus-5-6"}` | who answers on Auto |
| `RELAY_THINKING` | Haiku high, Sonnet and Opus 5.6 medium | `{"claude-opus-5-6": "high"}` lets it think longer |
| `RELAY_CHAT_TOKENS` | `96000,24000` | how much of a chat, for Max and for everyone else. `0`: the last eight exchanges |
| `RELAY_MEMORY_USD` | `2` | what memory, summaries and titles may cost us for one Max account and month. A quarter of it for Pro, a twentieth for the others |
