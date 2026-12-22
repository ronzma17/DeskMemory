# Found on screen

To-dos suggested from what was on the screen: messages nobody answered, things you said you would do,
things you wait for, and deadlines. Rewritten on 2026-12-21.

## Why

The first version searched the day's text for thirteen phrases ("I'll send", "我会") in every program,
sent the matching lines to the AI and showed whatever came back. Four things went wrong:

| What you saw | Why |
|---|---|
| Trash talk from a game became a to-do | The phrases are as common in games and novels as at work |
| An unanswered email was never found | It contains none of the phrases |
| New suggestions over and over | Every update asked about the same screens and got new words for them; ignoring compared words only |
| Suddenly nothing at all | Touching any to-do of a day froze that day's list, so later finds never showed |
| "Send it to the other party after the notice" | The AI saw one line of about 60 characters, without who or what |

## How it works now

1. **Only where people write to each other.** `talks.source()` is a list of mail and chat programs and
   sites. Games, videos, feeds, novels, AI chats, code and terminals are never looked at. Discord: only
   direct messages. Private windows: never.
2. **Read like a person reads.** Right after text recognition the positions of the words are known.
   `talks.read()` finds the pane with the messages, who they are with, which side each message is on
   and what stands at the end. A bubble without recognized text still counts as a message. About 5 ms per
   screenshot at 1440p, 18 ms at 4K, all on this computer. The last eight messages
   are kept next to the screenshot in the encrypted database, are deleted with it, and are gone after
   three weeks or when "Find to-dos for me" is turned off.

   Windows' recognition guesses at letters under about 20 pixels (100% and 125% display scaling) and leaves
   out two or three Chinese characters that stand alone. Lines with Chinese are read enlarged anyway
   ([measured](../benchmarks/small-letters)). With automatic AI on, the message area is also read once more as a
   whole with its letters enlarged to 28 pixels when they are smaller than 19, about 0.2 to 0.3 s and only
   when something in it changed. A name over a chat or a one-word answer is shown to it twelve times at once,
   in four ways, and what most of them say counts (10 ms).
3. **Who is waiting for whom.** `talks.waiting()` puts the screenshots of a week together per
   conversation and looks at how each one ends:

   | Kind | When |
   |---|---|
   | reply | They asked and got no answer for 3 hours (45 minutes when it says today / urgent) |
   | promise | You said you would, or said "ok" to a request, and nothing shows it is done |
   | chase | You wait for something for 2 working days (chat) or 3 (email) |
   | due | An automatic email names a date to pay or renew. Everything else automatic is left out |

   Not while you are in that conversation. In a group only when you are named, or everybody has to do it
   by a given time. An old email opened to look something up is not news.
4. **The AI decides,** together with the daily summary, so it costs no extra request: at most eight
   conversations and 2,400 characters, passwords and numbers blacked out as everywhere. It is told that
   an empty answer is a good answer.
5. **Checks on the answer.** It must name a conversation it was shown. Words that say neither who nor
   what are refused, and so are amounts and IDs that are not in the conversation.
6. **Never twice.** Each message is judged once (`found-log`), whatever words the AI finds for it. A "no"
   gets one more look a day later. Ignoring sticks to the message; two ignored from one conversation
   keep it quiet for a month.
7. **An AI is nobody waiting for you.** It hands out things to do in every answer and ends with an offer to
   help. Its own window or page is never read, also when the chat is called "Email for Outlook - Claude" or
   just "Outlook" (then the address or the note under the page tells). As a contact among people it is known by
   its name (元宝, Meta AI, AI助理; "Claude Martin" is a person), by the line "内容由AI生成" under its messages
   or by Slack's "APP" next to its name; in a group what it writes is left out. The answers a program offers
   under an email ("Yes, it is confirmed.") are nobody's words. For one under a name nobody knows the AI that
   decides is told. An AI saying "done" ticks nothing off either.
8. **A few, and they leave by themselves.** Three new ones a day, five at a time. Gone when you answered,
   when they answered, when the screenshot is deleted, and after 3 to 14 days.

## Measured (made-up screens and messages only)

* Reading: 52 drawn windows (WeChat, WhatsApp, Teams, Slack, Outlook, Gmail, DingTalk, QQ, LINE, Telegram and
  others, light and dark) in two sizes, read with Tesseract. The 29 the reader was written with: all right.
  The other 23 at the first try: 39 of 46 right; after fixing what they showed 44 of 46, the last two were
  not recognized at all by the text recognition used for the test.
* The same with the recognition the app really uses. Windows Server on GitHub with Microsoft's Chinese
  recognition gives letter for letter what the owner's PC gives, so all of this is from there:

  | Windows display scaling | 100% | 125% | 150% | 200% |
  |---|---|---|---|---|
  | 99 drawn pages (in Edge) read right, 21 Dec in the evening | 73 | 89 | 92 | |
  | now | 96 | 97 | 99 | 98 |
  | of the 40 that should be, reach the AI now | 40 | 39 | 40 | 40 |
  | time for the second look per page, on GitHub's machine | 0.25 s | 0.23 s | 0.19 s | 0.02 s |
  | 40 short Chinese names in a chat window: read at first, 21 Dec | 18 | 24 | 32 | |
  | the same since every line is read enlarged | 29 | 36 | 39 | |
  | the same, shown twelve times | 38 | 37 | 40 | |
  | 140 short names, shown twelve times | 124 | 135 | 139 | 140 |

  tools/found_screens.py (16 windows in two sizes): 27 of 32 before, 32 now. macOS 31 of 32.
* Windows levels a picture before it reads and gives the places of the words on the levelled one. On nearly
  empty screens it saw a tilt of 1 to 3 degrees that wasn't there (3 of 38 pictures): places up to 33 pixels
  off, sides of a chat mixed up, and a black box beside the password it should cover. Turned back since.
* Characters read in two halves (亻尔 for 你, 氵肖 for 消) are put together again, for the search too.
* With an AI in it: 47 more drawn windows in two sizes (Claude, ChatGPT, DeepSeek and 豆包 pages, 元宝, Meta AI,
  Copilot, DingTalk, Feishu and Slack assistants, an AI in a group, panels next to a mail, offered answers).
  Before this was looked at, five of the assistants among the contacts passed for people waiting for an answer.
  Now those with a known name don't. One called 小美 did where the small label under it couldn't be read.
* Wording: of 40 requests and promises written after the patterns, 26 were recognized, 9 more reached the AI as
  a "maybe" and 5 did not (added since). Other messages: none recognized as either, nearly all of theirs go
  along as a "maybe". Those come last and fill at most half of a request.
* Three weeks with 1,000 chat screenshots a day: 4.6 MB, 0.14 ms to keep one, 0.4 s to go through a week.

* The AI's judgement, 23 made-up conversations on the owner's account, 22 Dec: claude-haiku-5-5 23 right, gemini-3.8-flash
  23 in two runs, gemini-3.5-flash-lite 22 (it left out a lease that was promised a week ago; what the user waits for
  has an example in the instructions since). With all three nothing came up that shouldn't.

Not measured: real mail and chat windows. Three tools for that:

```
python tools/found_screens.py           # draws 16 windows in two sizes and reads them with this computer's recognition
python tools/found_eval.py              # 23 made-up conversations through your AI: uses 3 daily updates
python tools/day_report.py 2026-12-22   # counts only: how many mail and chat screens could be read
```
