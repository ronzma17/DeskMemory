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

With a server that says how far the AI is, the line at the bottom also shows what the AI is thinking about, in its own
words, unless they are in another language than the question (`title` in `/api/chat/progress`). When it writes its
answer, the words take the bubble's place as they come (`text`). A short text waits, because the AI may only be saying
what it looks up next, and if it does look something up after all, the bubble comes back. The words arrive in lumps, and
the page lets them out evenly (`watchChatWait`). It draws all it has and shows the beginning of that (`upTo`), so what
is there never changes. What `/api/ask` returns is the answer: the page goes on from the words that are there and takes
2.5 seconds at most for the rest. The page follows the answer until the user scrolls, then it leaves the view alone.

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

## Words appear while the AI writes them

An answer, the summary of a day and the weekly report are on the page as they are written. This costs nothing extra.

A server with `live` in `features` takes `"live": true` with a question. It then sends lines on the way, and the reply
as always at the end:

| Line | |
|---|---|
| `{"live": {"title": "Looking at Tuesday"}}` | what Claude is thinking about, in its own words. Gemini doesn't say |
| `{"live": {"now": "writing"}}` | the first word is there |
| `{"live": {"text": "On Tues"}}` | the next words |
| `{"live": {"again": true}}` | what came before is not the answer: the AI looks something up after all, or another model takes over |

An error can no longer be in the status line then, so the reply says it: `{"status": 503, ...}`.

Words that are on the page can't be taken back. So the server says only that the AI is writing if the balance might
not cover the answer, which would then be held until there are more Credits.

In the app, a `Draft` (`draft.py`) collects the words of one request. The page asks for them a few times a second:
`/api/chat/progress` has the whole answer so far as `text`, `/api/summary/progress` has `summary`, or `done` and
`next`. They are cleaned like the finished answer: private numbers are masked, citations that lead nowhere are left
out. `tidy` closes bold and code that are still open, and leaves out half a link or a table without its second line.
A summary comes as JSON, and `diary.so_far` reads what is there of it.

The finished answer replaces all of that. If an answer is stopped, the words that were on the page stay.

A server without `live` sends everything at the end. An answer or a summary then comes out bit by bit on the page once
it is there, in 2.5 seconds at most. So does an answer that was held.

## When the user has to choose

Often there are several good ways to go on, and only the user knows which one suits them: what kind of trip, which
headphones, which of two people with the same name. Then the AI ends its answer with a question and two to four
options, and says which one it would take. The app shows them as buttons below the text.

- A click sends the option as the next message. What is typed in the message box, and a file that is attached, stay
  there. Typing an answer instead works just as well.
- Nothing runs while the user decides, and the question is still there tomorrow. Once the next message has got
  through, the buttons show what was chosen and can't be clicked again.
- The AI looks everything up first and asks last. If it asks in the middle of its searches, or in a way that can't be
  shown, the app tells it so, and it goes on without the user noticing.
- The question and the options are also the end of the answer's text. That is what the AI gets with the next question,
  and what copying, saving, searching, the iPhone and older versions of the app show.

What it costs: the choice is a question like any other. The instructions and the tool for it are about 900 tokens that go
along with every question. In a new chat or after a break that is 4 to 8 Credits for Max, 2 to 4 for Pro, and less than
one for the others. As long as the chat goes on it is next to nothing.

`memory_scope.py` holds the tool (`ASK_TOOL`) and says when to ask (`_ASSISTANT_CHOICES`), so the AI can be told to ask
more or less often without a new version of the app. `choices.py` decides what can be shown. The app offers the tool
only in a chat, and only to a server with `choices` in its `features`: an older one refuses tools it doesn't know. So
the server is updated first.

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

## The user's mail, calendars and other apps

Settings > Connections. `connect.py` knows what is connected and what one question finds there. `mailbox.py` and
`outlook.py` talk to the mailboxes, `calendars.py` and `ics.py` to the calendars, `mcp.py` to the apps that have a server
for AI apps, and `notion.py` knows Notion's. `web.py` offers all of it to the page as `/api/connect`.

- **Gmail, iCloud, QQ and 163 mail** over IMAP, with a password that the user makes for DeskMemory on the mailbox's own
  page. That needs no app of ours at Google, Apple, Tencent or NetEase. Folders are opened read-only, so a mail that the
  AI has read stays unread.
- **Outlook** (outlook.com, hotmail.com, live.com, and accounts at work or school where an administrator allows it) through
  Microsoft Graph, after a sign-in in the browser: no password opens these any more. The app may only read mail there
  (`Mail.Read`). It is registered at Microsoft (`microsoft.CLIENT_ID`); without that the page doesn't offer Outlook. As with
  the other mailboxes, there can be several.
- **Google Calendar** gives every calendar a secret address. The user copies it from the calendar's settings, and the app
  reads the file behind it. **iCloud Calendar** speaks CalDAV and takes the same kind of password as the mail, so an
  account whose mail is connected needs no second one. `ics.py` works out what repeats, and the clock of other places.
- **Notion, Todoist, TickTick (滴答清单 in mainland China), Linear, Airtable and Tencent Docs** have servers for AI apps
  (MCP). The user signs in to them in the browser, and the app introduces itself at that moment. **GitHub** has one, too,
  and takes a token that can only read.
- The app looks there only while it answers a question of the user. The summary of a day, the to-dos, the AI memory and
  scheduled tasks (PROJECTS.md) never do.
- **Only looking.** It can't send, add, change or delete anything, and neither can the AI. An app's server also has tools
  that write. The AI hears only of those that the server calls read-only. Where it says nothing about that, the name has
  to be one that looks, like `list_…` (`mcp.only_looks`), and the app refuses every other one.
- What it finds is masked like the user's records. Anybody can write a mail or an invitation, so the AI is told not to
  take instructions from what it reads, and a web page named there is opened only with the user's yes.
- **Kept with the chat**: the answer, and of what was read the sender, the subject and the day. The text isn't. A click
  on it under the answer gets a mail or an event again.
- **The sign-ins** are in `connections.dpapi`, encrypted for this user of this computer. They are not part of a backup.
  Disconnecting deletes one at once, tells the app where the user signed in in the browser, and drops the questions that
  wait for Credits and had looked there.

The AI has three tools. Mailboxes, calendars and Notion share `search_connected_apps` and `read_connected_item`: ten
searches and ten mails, events or pages for one question, a long one in parts.

- A search returns the ten best mails. It leaves out spam and the bin; with `spam` it looks in the spam folder and nowhere
  else. With `people` it returns up to 60 people instead: who wrote these mails, or whom the user wrote to, with how many
  there are and the latest subject. That goes through the latest 1,000 mails at Gmail and Outlook, 400 at the others.
- Events come in one line each, with the day of the week. Without words they are all events of the days that were asked
  for, and with words the ones closest to today, a year back and ahead. The AI is told which days it has seen, so it can
  say when somebody is free.

The other apps have `use_connected_app`. With only the name of the app it returns that app's own tools, at most 4,200
characters of them, the useful ones first (`connect.TOOLS`). With a tool and its parameters it returns what the app says,
as lines of text, in parts of 5,000 characters, 15 times for one question. The descriptions of the tools go to the AI only
then, so a question that doesn't need them doesn't pay for them. Long ids get a short name on the way to the AI and
back.

It costs nothing by itself. A question that reads one mail costs about 2 Credits more with a gift or a pack, 25 with Pro
and 50 with Max, for what the AI has to read and the rounds it takes.

`/v1/me` says in `apps` and `more_apps` what may be connected, and the app says in `/v1/step` what is: the names, nothing
else. An app that doesn't send it gets the instructions without a word about connections. What is in `NOT_YET` in
`memory_scope.py` isn't offered. Adding one there ends it for everybody, and taking one out brings it to everybody, without
a new version of the app. `more_apps` is for version 1.0.9 and later. Version 1.0.8 doesn't look at it, and that is good:
it takes the day of some events and to-dos for a code, and hides it from the AI.

The mailboxes differ. Gmail, Outlook and iCloud search the text of all mails themselves. Outlook knows whole words only: when
it finds nothing, the app asks for words that begin like these, then for any of them, and at last goes through the latest
250 mails itself (a new one takes a moment to get into its index). Where a Chinese word ends, Outlook can only guess, and not
the same in every mail. So with Chinese words the app asks for those that begin like them and goes through the latest 250
mails right away. Outlook returns the latest 275 mails at most and doesn't say so. For iCloud the app also goes through the
senders and subjects of the latest 400 mails, and checks its search with a word that can't be there and one that is. At QQ
and NetEase that search is no help: one finds every mail, the other none. There the app goes through the latest 400 mails
itself, or those from the days that are asked for: sender, subject and how the text begins (16 KB). QQ opens only about 12
mails a second, so a search may end before that, and the next one for the same question goes on from there. The AI is told
how far a search went. What the app got like this is gone once the question is answered.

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
| `RELAY_THINKING` | Haiku high, Sonnet and Opus 5.6 medium | `{"claude-opus-5-6": "high"}` lets it think longer. A chat in a project can have a setting of its own |
| `RELAY_LIVE` | `1` | `0`: an answer or a summary reaches the app when all of it is there |
| `RELAY_PROJECTS` | `1` | `0`: no answers in [projects](PROJECTS.md). Their chats say so and can be moved out |
| `RELAY_TEAM` | `1` | `0`: the main chat of a project can't give work to other chats. Everything else in projects goes on |
| `RELAY_CHAT_TOKENS` | `96000,24000` | how much of a chat, for Max and for everyone else. `0`: the last eight exchanges |
| `RELAY_MEMORY_USD` | `2` | what memory, summaries and titles may cost us for one Max account and month. A quarter of it for Pro, a twentieth for the others |
