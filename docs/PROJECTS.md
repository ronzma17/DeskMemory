# Projects

Chats that belong together, with instructions, files, settings and memories they share. The main chat of a project can
give work to its other chats, and scheduled tasks run by themselves.
Written on 2026-12-25. Desktop only. How an answer comes about and what it costs outside a project is in
[AI_ANSWERS.md](AI_ANSWERS.md), what the AI remembers in [AI_MEMORY.md](AI_MEMORY.md).

| | Set for the project | Can differ in each chat |
|---|---|---|
| Instructions, 16,000 characters | yes | a text of its own goes along as well, and counts where the two differ |
| Model, and how long the AI thinks | yes, the main chat may have another model | yes |
| May it go online, search this computer, use memories | yes | yes |
| Files and notes | yes | |
| Memories that only this project knows | yes | |
| Goal, icon, color, notifications, pause | yes | |

A setting nobody has touched goes with the level above it: the chat with its project, the project with the app.

## What goes along with a question

`projects.brief` puts it together on this computer, after the same redaction as everything else.
`memory_scope.project_parts` turns it into words on the server, which stores none of it.

1. The app's own instructions, the same for everybody.
2. The project: name, goal, instructions, its memories, short files, the names of the longer ones.
3. What only this chat has: its own instructions, its part in the team, a search that is turned off.

Each of these is a block of its own, in this order, and the second one is the same in every chat of the project. So the
next chat finds the first two in Claude's cache for the next five minutes. For the same reason every chat gets the same
tools, also those that only the main chat may use.

The words of the user count as instructions, below those of the app. What is written in a file is material and never an
instruction. Nothing in either can close the block it is in.

## Files

Files and notes that have 2,000 tokens together go along in full, the short ones first. The AI looks into the others
with `read_project_files`, here on this computer: the passages that fit a few words, or one file part by part. An
uploaded file stays in the library, and the project only points to it. Deleted there, it is gone here, too.

## Memories of its own

With "Keep what it learns here in this project", what the AI notes stays in the project. All of its chats know it, no
other chat does, and the AI can't look into the project's chats from outside. Memories from outside that fit a question
still go along, unless "Use AI memory" is off.

## The main chat gives work to others

`team.py`. The AI of the main chat has three tools: `start_chats` (at most five), `message_chat` and `read_chat`.
A chat that may look into earlier chats (Max) can use `read_chat` as well, which costs less than searching for them.
Nothing happens before its answer is done. Then each part becomes a question in a chat of its own, and a job: a row in
the database that says who works on what. One thread moves the jobs on. It goes only by what the chats say in the
database, so closing the app, a lost connection or running out of Credits cost time and nothing else.

- At once: 5 chats with Max, 3 with Pro, 2 with Credits, 3 with a Google key of your own. The rest waits in line.
- What a chat comes back with is shown in the main chat with its beginning, and with what it asks the user, if it does.
  The AI gets the same with the next question. When all parts are done, one more answer puts them together, with up to
  40,000 characters of results.
- A chat that needs the user ends its answer with a choice (`ask_user`) or with a line that says `[ask]`, which the app
  hides. It shows "Needs your reply", and the work goes on with the answer, given there or in the main chat.
- What went wrong because of the connection or the server is tried again after one minute and after four.
- Without Credits the jobs stop and go on by themselves when there are some again. This can be turned off.
- What has waited for more than a day, or since somebody else signed in, begins only when the user says so.
- Options of a project: ask before new chats start (off), put the results together (on), go on after the Credits are
  back (on), notifications for everything, only when it needs you (default), or never.
- A chat that was given work can't give work to others. What the user asks there once it is done, or has failed, isn't
  reported. The main chat can read it.

## Scheduled tasks

Every day, workday, week or month at a set time, as a new chat each time or in the main chat. Only the app in the tray
does this, so DeskMemory has to be running. The window may be closed.

- When its time comes, the task becomes a question that waits in its chat, and a job like the ones above. The AI is told
  that it is a scheduled task, when it runs and when it ran last, and that nobody waits in front of it.
- Missed because the app was closed or the computer asleep: it runs once at the next start, however many times it missed.
- Not made up for: what came up while the project was paused or archived, or the task switched off. The same goes for
  a changed time, which counts from the moment of the change.
- It waits while a game is in front, and without a connection. A run that isn't done yet is not started a second time.
- "Run now" runs it once and leaves its next time as it is.
- The user has set it up, so it also runs with automatic AI turned off. Nothing is learned from its question.
- The AI can't add one by itself. It tells the user where that is.
- It never looks in the user's mail, calendars or other connected apps, and neither do the chats that get work from it
  (`team.asked`): the app says that the AI looks there only when the user asks something.

## What it costs

Like any question, plus what the project adds. Estimated in Credits, with a stand-in for Claude that keeps its cache by
the documented rules and always answers with 500 tokens. Instructions of 600 characters, no web.

| | Pro | Max |
|---|---|---|
| First question in a new chat, outside a project | 24 | 51 |
| The same in a project | 29 | 60 |
| In another chat of it, within five minutes | 6 | 12 |
| A scheduled task in a new chat, no lookup / two lookups | 33 / 47 | 69 / 97 |
| One job in three chats, with the answer that puts it together | 105 | 208 |

Longer instructions cost more: 1,000 tokens of them 2.5 Credits with Pro and 5 with Max when they aren't in the cache,
next to nothing when they are. Real answers are often longer, and searches of the web come on top. Measured with the real
AI on 2026-12-25, with Max and without the web: one job in three chats 655, a scheduled task that searched the other
chats seven times 218.
`server/tests/test_projects_with_claude.py` and `test_team_with_claude.py` keep this from getting worse.

## Where it is kept

In the encrypted database of this computer: `projects` has one row for each project, `project_items` one for each chat,
file, memory, task and job. Chats stay where they always were, in `chats`. The encrypted cloud backup includes all of it.
Two computers with the same account join their projects like everything else, and the later change of a row wins. Jobs
stay where they are.

App versions up to 1.0.7 don't know the two tables. They show the chats of a project among the others and change nothing
here, but they don't take projects along when two computers are joined.

## On the server

| Setting | Default | |
|---|---|---|
| `RELAY_PROJECTS` | `1` | `0`: no answers in projects. Their chats say so and can be moved out |
| `RELAY_TEAM` | `1` | `0`: the main chat can't give work to others. Everything else goes on |

`/v1/me` tells the app with `projects` and `team` in `features` what is on, and how many chats may work at once. The
server refuses fields and tools it doesn't know. So it is updated first, the beta server and then the other one, and the
desktop app after that. Scheduled tasks need the same: without `projects` in `features` they wait.
