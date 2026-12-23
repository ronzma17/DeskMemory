# AI memory

What the AI knows about you in every chat: "Mom doesn't eat spicy food" said in one chat counts in the next.
Written on 2026-12-23. Desktop only; the iPhone app doesn't have it yet.

| | Credits, Pro, Max | Max only |
|---|---|---|
| Add, edit, pin, delete, import from another AI | yes | |
| "Remember that...", "forget that..." in a chat | yes | |
| Memories that fit go along with a question | yes | |
| Notes lasting facts down from chats by itself | | yes |
| Looks into all earlier chats | | yes |
| Learns from daily summaries (off by default) | | yes |

When a subscription ends, what is remembered stays and can be seen, changed and deleted.

## How it works

1. **One sentence each** (`memories.py`), in the encrypted database, at most 300 characters. They don't
   expire. Passwords, codes, and card and document numbers are taken out before anything is saved.
   Deleting one overwrites its words; a hash stays, so it isn't learned again and your other computers
   delete theirs. The encrypted cloud backup includes them.
2. **Only the ones that fit go along** (`recall.py`, `subjects.py`). Decided on this computer, in about
   30 ms with 5,000 memories: shared words, people ("my mum", "Dana") and subjects ("where shall we eat"
   needs what people can't eat). Up to 24 memories or 1,500 tokens. How you want to be answered and
   pinned ones always go along. The AI also gets the subjects of the rest with their numbers, and can ask
   for more with `recall_memories`. Without any memories a question carries nothing extra.
3. **Cues** help with step 2. When a memory is new, the AI writes down once in which words you might bring it
   up ("dessert, milk tea, fruit" for diabetes). They stay in the database and are never shown.
4. **The AI sees numbers** (mem1, mem2), can only change what it was shown, and says at the end which ones
   shaped the answer. The app hides that line and shows "Used 2 memories" (`notebook.py`).
5. **It writes only when you say so.** `save_memory` and `forget_memory` work only when your own message asks
   for it. A web page, a file or a screenshot that says "remember this" changes nothing.
6. **By itself, with Max** (`learn.py`). After the answer, your own words go to `/v1/remember`, which says what
   is worth knowing in a few months. Each suggestion must quote you, or it is dropped. A newer fact
   replaces the older one, by the day it was said. Health, religion, money trouble and the like wait
   for a yes, and so does everything from a daily summary. "Don't remember this" is respected.
7. **Every change can be taken back** under the answer, exactly that change, until the app is closed.
8. **Earlier chats** (`past_chats.py`) are searched on this computer when you refer to one. The AI gets the
   eight exchanges that fit best, three at most from one chat.

## What leaves this computer

- With a question: the memories that fit.
- Once per new memory: its text, for the cues.
- With Max, after a question: your message, the two exchanges before it, and up to 20 memories about the
  same things.
- With "Learn from daily summaries": the text of each day's summary, once.

All of it passes the same redaction as questions. The server stores none of it. "Use memories in answers" turned
off stops all of the above. `RELAY_ASSISTANT=0` turns memory, automatic web search and the assistant's answers
off on the server; `RELAY_MEMORY_USD` is what noting down may cost for one Max account and month.

## How well the right ones are picked

Made-up people with 20 to 34 memories and the questions they would ask, each set measured before anything
was changed for it. "Found" is the share of the memories a good answer needs that went along.

| Set | Found | Without cues |
|---|---|---|
| Chinese, first person | 90% | 63% |
| Chinese, second person | 91% | 59% |
| English | 100% | 87% |
| [PrefEval](https://github.com/amazon-science/PrefEval), 51 preferences and questions by others | 96% | 78% |

About one memory per question goes along without need. A question about nobody ("What does bubble sort
mean?") gets none. `tests/test_recall.py` keeps these from getting worse. The cues of these sets were not
written by the AI that writes them in the app.

## Good to know

- Deleting a memory doesn't delete the chat it came from. Deleting a chat, or a day's records, takes along
  only what still waits for a yes.
- Two computers with the same account join their memories like everything else. The later change wins,
  also when it was a deletion.
- A database from before has no `memories` table; it is added on start. Older versions of the app ignore it.
