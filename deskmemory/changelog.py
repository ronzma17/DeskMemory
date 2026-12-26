"""What's new (12-08): the update log shown in Settings, and an optional check for a newer
version on GitHub.

Why the log lives here, in Python, and not in a .json next to index.html: this file is part
of the program, so the packaged .exe always carries it (a loose data file would need its own
line in packaging/deskmemory.spec, and it's easy to forget).

How to release a new version:
    1. bump __version__ in deskmemory/__init__.py (and pyproject.toml)
    2. add an entry at the TOP of CHANGES below, in all three languages
    3. tag it on GitHub (`git tag v0.3.0; git push --tags`) and make a Release from the tag:
       the "check for updates" button reads the newest Release
"""
from __future__ import annotations

import json
import sys
import platform
import re
import time
import urllib.request

from . import __version__

REPO = "ronzma17/DeskMemory"
REPO_URL = f"https://github.com/{REPO}"
CHECK_EVERY = 24 * 3600          # the automatic check asks GitHub at most once a day

# newest first. "items" per language; the page falls back to English.
CHANGES: list[dict] = [
    {"version": "1.0.9", "date": "2026-12-27", "items": {
        "en": [
            "New in Connections: Google Calendar, iCloud Calendar, TickTick, Todoist, Notion, Linear, Airtable and Tencent Docs. Once connected, you can ask things like “Am I free Wednesday afternoon?” or “What’s left to do this week?” The AI can only read. It can’t change or delete anything. Find them in Settings → Connections.",
            "Fixed long update notes and the keyboard shortcuts list running past the window with no way to scroll.",
            "Fixed to-dos added more than 60 days ago disappearing when you check them off. They now go to Done lately, like the others.",
            "Our updated privacy policy explains the new connections."],
        "zh-Hans": [
            "「连接」新增 Google 日历、iCloud 日历、滴答清单、TickTick、Todoist、Notion、Linear、Airtable 和腾讯文档。连上后可以问 AI「周三下午有空吗？」「这周还有什么没做完？」。它只能看，不能修改或删除。入口在「设置 → 连接」。",
            "修复更新内容太长时弹窗超出窗口、不能往下滑的问题，「快捷键」弹窗也一起修好了。",
            "修复 60 天以前记下的待办打勾后就找不到的问题，现在会照常出现在「最近完成」里。",
            "隐私政策补充了新增连接的说明。"],
        "zh-Hant": [
            "「連接」新增 Google 日曆、iCloud 行事曆、TickTick、Todoist、Notion、Linear、Airtable 和騰訊文檔。連上後可以問 AI「週三下午有空嗎？」「這週還有什麼沒做完？」。它只能看，不能修改或刪除。入口在「設定 → 連接」。",
            "修復更新內容太長時彈出視窗超出畫面、不能往下捲動的問題，「快速鍵」視窗也一起修好了。",
            "修復 60 天以前記下的待辦打勾後就找不到的問題，現在會照常出現在「最近完成」裡。",
            "隱私權政策補充了新增連接的說明。"],
    }},
    {"version": "1.0.8", "date": "2026-12-26", "items": {
        "en": [
            "Connect your email and GitHub. It works with Gmail, Outlook, iCloud, QQ and 163 Mail. When you ask something like “What day did my landlord say the rent is due?”, the AI looks there. It can only read. It can’t send, change or delete anything. Find it in Settings → Connections.",
            "New: projects. Keep the chats, files and instructions for one thing together, with settings for each chat. The main chat can give work to several chats at once, and tasks can run at times you set.",
            "See what the AI looks up, and how much it finds, while it works on your answer. Answers, daily summaries and weekly reports now appear while they are being written.",
            "When there are several ways to go, the AI now offers you options to choose from. Click one, or type your own answer.",
            "Two bigger sizes of Max, with 10 and 25 times the Credits of Pro. New $50 and $100 Credit packs, and automatic reload at 40% off.",
            "Subscribing or upgrading comes with one free reset that brings back the plan Credits you’ve used, valid for three months.",
            "When you import what another AI remembers about you, DeskMemory now asks it for much more, from your work and habits to what you like. If the answer is long, you can copy it in parts.",
            "DeskMemory and Quick Search open faster, and so do the clipboard and screenshots on a Mac. Shortcuts work as soon as you sign in to your computer. If another program was using one, it works again by itself once that program lets it go.",
            "Today is easier to read: no more long web addresses or words added by the browser, and very long names are cut short.",
            "On Windows, DeskMemory takes screenshots again while a game or video is full screen, one every 15 seconds. This update sets it for everyone; you can choose again in Settings → General → Smooth. Game clients, such as the League of Legends client, are captured as usual, too.",
            "The memory you had before restoring a backup is now listed in Storage. You can delete it any time, and new ones are deleted after 14 days. “Free up space” shows your options sooner.",
            "After a power cut or a damaged file, DeskMemory repairs itself, or helps you get your records back. One damaged screenshot no longer keeps cloud backup from turning on or stops automatic clean-up.",
            "DeskMemory now tells you when your sign-in has expired. Sign in again, and cloud backup and AI carry on.",
            "Fixed some Macs and freshly set up Windows PCs not being able to connect or sign in.",
            "Fixed updates inside the app not being installed, and “Check for updates” now tells you more. If you have version 1.0.7 or earlier, please download this version from our website and install it once. Your records stay.",
            "Fixed an occasional error the first time you open the app, nothing happening when you open it again after closing its window, and Chats sometimes getting stuck while loading.",
            "The little brain has 18 new idle animations and a few hidden surprises.",
            "Our updated privacy policy explains connections, projects and the online times our server keeps."],
        "zh-Hans": [
            "可以连接邮箱和 GitHub 了，支持 Gmail、Outlook、iCloud、QQ 和 163 邮箱。提问时 AI 会去里面找答案，比如「房东说几号交房租？」。它只能看，不能发送、修改或删除。入口在「设置 → 连接」。",
            "新增「项目」：把一件事的对话、资料和指令放在一起，每个对话都能单独设置。主对话可以把事情分给几个对话同时做，也可以定好时间让 AI 自己做。",
            "问 AI 时，能看到它查了什么、找到几条。回答、每日小结和周报会边写边显示，不用等全部写完。",
            "有几种做法时，AI 会先列出选项让你选，点一下就行，也可以自己打字回答。",
            "Max 新增两档，点数是 Pro 的 10 倍和 25 倍。点数包新增 $50 和 $100。打开自动加购点数，享六折。",
            "订阅或升级会员，送一次免费重置，把用掉的套餐点数补回来，三个月内有效。",
            "导入其他 AI 的记忆时，会请它写得更全面，从工作、习惯到喜好都包括。回答很长时，可以分几次复制。",
            "DeskMemory 和快速搜索打开得更快，Mac 上的剪贴板和截图也是。登录电脑后快捷键马上就能用，被其他程序占用的快捷键，在对方放开后会自动恢复。",
            "今天页更好读了：不再夹着长网址和浏览器自己加的英文，太长的名字会缩短。",
            "Windows 上全屏玩游戏或看视频时，会恢复截图，每 15 秒一张。这次更新会统一改成这个设置，可以在「设置 → 通用 → 流畅优先」里重新选择。打开英雄联盟客户端等游戏平台时，也会照常截图。",
            "恢复备份前的旧记忆会列在「存储空间」里，可以随时删除，新留下的 14 天后自动删除。「释放空间」的选项出来得更快。",
            "断电或文件损坏后，DeskMemory 会自动修复，修不好时会带你一步步恢复记录。一张损坏的截图也不会再让云备份和自动清理停住。",
            "登录过期时会提醒你，重新登录后云备份和 AI 会自动继续。",
            "修复部分 Mac 和刚装好的 Windows 电脑连不上服务器、登录不了的问题。",
            "修复在应用里更新装不上的问题，「检查更新」也说得更清楚了。1.0.7 和更早的版本，请到官网下载这一版安装一次，记录都会保留。",
            "修复第一次打开时偶尔出错、关掉窗口后再打开没有反应，以及「对话」页有时一直停在加载中的问题。",
            "小脑袋多了 18 个闲置动画，还藏了几个新彩蛋。",
            "隐私政策补充了「连接」、「项目」和在线时间的说明。"],
        "zh-Hant": [
            "可以連接信箱和 GitHub 了，支援 Gmail、Outlook、iCloud、QQ 和 163 信箱。提問時 AI 會去裡面找答案，例如「房東說幾號交房租？」。它只能看，不能傳送、修改或刪除。入口在「設定 → 連接」。",
            "新增「專案」：把一件事的對話、資料和指令放在一起，每個對話都能單獨設定。主對話可以把事情分給幾個對話同時做，也可以定好時間讓 AI 自己做。",
            "問 AI 時，能看到它查了什麼、找到幾筆。回答、每日摘要和週報會邊寫邊顯示，不用等全部寫完。",
            "有幾種做法時，AI 會先列出選項讓你選，點一下就行，也可以自己打字回答。",
            "Max 新增兩檔，點數是 Pro 的 10 倍和 25 倍。點數包新增 $50 和 $100。開啟自動加購點數，享六折。",
            "訂閱或升級會員，送一次免費重設，把用掉的方案點數補回來，三個月內有效。",
            "匯入其他 AI 的記憶時，會請它寫得更全面，從工作、習慣到喜好都包括。回答很長時，可以分幾次複製。",
            "DeskMemory 和快速搜尋開啟得更快，Mac 上的剪貼簿和截圖也是。登入電腦後快速鍵馬上就能用，被其他程式佔用的快速鍵，在對方放開後會自動恢復。",
            "今天頁更好讀了：不再夾著長網址和瀏覽器自己加的英文，太長的名字會縮短。",
            "Windows 上全螢幕玩遊戲或看影片時，會恢復截圖，每 15 秒一張。這次更新會統一改成這個設定，可以在「設定 → 一般 → 流暢優先」裡重新選擇。開啟英雄聯盟用戶端等遊戲平台時，也會照常截圖。",
            "還原備份前的舊記憶會列在「儲存空間」裡，可以隨時刪除，新留下的 14 天後自動刪除。「釋放空間」的選項出來得更快。",
            "斷電或檔案損壞後，DeskMemory 會自動修復，修不好時會帶你一步步還原記錄。一張損壞的截圖也不會再讓雲端備份和自動清理停住。",
            "登入過期時會提醒你，重新登入後雲端備份和 AI 會自動繼續。",
            "修復部分 Mac 和剛裝好的 Windows 電腦連不上伺服器、登入不了的問題。",
            "修復在應用程式裡更新裝不上的問題，「檢查更新」也說得更清楚了。1.0.7 和更早的版本，請到官網下載這一版安裝一次，記錄都會保留。",
            "修復第一次開啟時偶爾出錯、關掉視窗後再開啟沒有反應，以及「對話」頁有時一直停在載入中的問題。",
            "小腦袋多了 18 個閒置動畫，還藏了幾個新彩蛋。",
            "隱私權政策補充了「連接」、「專案」和在線時間的說明。"]}},
    {"version": "1.0.7", "date": "2026-12-23", "items": {
        "en": [
            "The AI now has a memory. What you ask it to remember also counts in later chats. See, change or delete it in Settings → General → AI memory. With Max, it also notes lasting facts by itself and can look into your earlier chats.",
            "Ask AI now goes online by itself when a question needs it, and can read web pages and PDFs. A search with sources costs 20 Credits, a page 5. The Web button next to the message box turns it off.",
            "On Auto, Claude Sonnet 5.6 now answers with Pro and Claude Opus 5.6 with Max. Long chats keep track of more, and you can also ask about things that aren’t in your records.",
            "While the AI works, you can stop it or send more. Ctrl + Enter interrupts it and sends your message at once (⌘ + Enter on Mac).",
            "Bring in what ChatGPT, Claude or Gemini remember about you, and the AI will use it in its answers. Find it in Settings → General.",
            "On a Mac, bring in your reminders and calendar with one click and see them in To-dos. They stay up to date, and the originals aren’t changed.",
            "Chats now get a short title that says what they are about.",
            "Maximized windows are now captured as usual when the taskbar is set to hide automatically.",
            "The tray icon's right-click menu now follows the language you choose in the app.",
            "Our updated privacy policy explains AI memory, web searches and importing."],
        "zh-Hans": [
            "AI 有记忆了。让它记住的事，换个对话也记得，可以在「设置 → 通用 → AI 记忆」里查看、修改和删除。Max 会员的 AI 还会自己记下长期信息，也能查找以前的对话。",
            "问 AI 时，需要就会自动联网，还能打开网页和 PDF。一次有来源的搜索 20 点，打开一个网页 5 点。点一下输入框旁的「联网」就能关掉。",
            "自动模式换上了更强的模型：Pro 用 Claude Sonnet 5.6，Max 用 Claude Opus 5.6。长对话能记住更多前面说过的内容，和电脑记录无关的问题也可以问。",
            "AI 回答时可以随时停止，也可以接着发消息。按 Ctrl + Enter 会打断它，立刻发送（Mac 上是 ⌘ + Enter）。",
            "可以导入 ChatGPT、Claude、Gemini 记得的关于你的内容，问 AI 时会用到。入口在「设置 → 通用」。",
            "Mac 上可以一键导入提醒事项和日历，在「待办」里查看。之后会自动更新，原来的内容不会改动。",
            "对话会按内容自动起一个简短的标题。",
            "任务栏设为自动隐藏时，最大化的窗口也会正常截图。",
            "托盘图标的右键菜单会跟随应用里设置的语言。",
            "隐私政策补充了 AI 记忆、自动联网和导入的说明。"],
        "zh-Hant": [
            "AI 有記憶了。讓它記住的事，換個對話也記得，可以在「設定 → 一般 → AI 記憶」裡查看、修改和刪除。Max 會員的 AI 還會自己記下長期資訊，也能查找以前的對話。",
            "問 AI 時，需要就會自動聯網，還能打開網頁和 PDF。一次有來源的搜尋 20 點，打開一個網頁 5 點。點一下輸入框旁的「聯網」就能關掉。",
            "自動模式換上了更強的模型：Pro 用 Claude Sonnet 5.6，Max 用 Claude Opus 5.6。長對話能記住更多前面說過的內容，和電腦記錄無關的問題也可以問。",
            "AI 回答時可以隨時停止，也可以接著傳訊息。按 Ctrl + Enter 會打斷它，立刻傳送（Mac 上是 ⌘ + Enter）。",
            "可以匯入 ChatGPT、Claude、Gemini 記得的關於你的內容，問 AI 時會用到。入口在「設定 → 一般」。",
            "Mac 上可以一鍵匯入提醒事項和行事曆，在「待辦」裡查看。之後會自動更新，原來的內容不會更動。",
            "對話會依內容自動取一個簡短的標題。",
            "工作列設為自動隱藏時，最大化的視窗也會正常截圖。",
            "系統匣圖示的右鍵選單會跟隨應用程式裡設定的語言。",
            "隱私權政策補充了 AI 記憶、自動聯網和匯入的說明。"]}},
    {"version": "1.0.6", "date": "2026-12-23", "items": {
        "en": ["In Ask and Chat, select Online and send your question to search the web without a second confirmation.",
               "The chat input stays at the bottom of the window. Messages and conversation titles scroll independently."],
        "zh-Hans": ["在问 AI 和聊天里，选中 Online 后发送问题即可联网搜索，不再弹出确认框。",
                    "聊天输入框固定在底部，聊天内容和左侧对话列表可分别滚动。"],
        "zh-Hant": ["在問 AI 和聊天裡，選取 Online 後傳送問題即可聯網搜尋，不再顯示確認視窗。",
                    "聊天輸入框固定在底部，聊天內容和左側對話清單可分別捲動。"]}},
    {"version": "1.0.5", "date": "2026-12-23", "items": {
        "en": [
            "Use Alt+V for Clipboard, Alt+1–9 to paste, Alt+` for a screenshot, Alt+M for Quick Search and Alt+P to pause or resume recording. On Mac, use Option in place of Alt.",
            "This update resets these shortcuts once, including custom and disabled keys. You can change them again in Settings.",
            "Excel cells now appear as searchable text when available. Wide image previews show the whole image.",
            "Opening Clipboard for the first time turns on history and AI lookup. If you ask about copied items, matching text may be sent to AI. You can turn either feature off in Clipboard settings."],
        "zh-Hans": [
            "Alt+V 打开剪贴板，Alt+1–9 粘贴对应记录，Alt+` 截图，Alt+M 快速搜索，Alt+P 暂停或继续录制。Mac 上用 Option 代替 Alt。",
            "升级后，这些快捷键会重置一次，包括之前自定义或关闭的按键。之后仍可在设置里修改。",
            "从 Excel 复制单元格时，优先显示可搜索的文字。长条图片也能完整预览。",
            "首次打开剪贴板即可使用，默认开启历史记录和 AI 检索。向 AI 询问复制内容时，可能会发送匹配的文字。两项功能都可在剪贴板设置里关闭。"],
        "zh-Hant": [
            "Alt+V 開啟剪貼簿，Alt+1–9 貼上對應記錄，Alt+` 截圖，Alt+M 快速搜尋，Alt+P 暫停或繼續錄製。Mac 上用 Option 代替 Alt。",
            "更新後，這些快速鍵會重設一次，包括先前自訂或停用的按鍵。之後仍可在設定裡修改。",
            "從 Excel 複製儲存格時，優先顯示可搜尋的文字。長條圖片也能完整預覽。",
            "首次開啟剪貼簿即可使用，預設啟用歷程記錄和 AI 檢索。向 AI 詢問複製內容時，可能會傳送相符的文字。兩項功能都可在剪貼簿設定裡關閉。"]}},
    {"version": "1.0.4", "date": "2026-12-22", "items": {
        "en": [
            "Searchable text now takes less than half the space.",
            "Screenshots now pause while you play a game, to avoid skipped frames."],
        "zh-Hans": [
            "文字记录占用的空间减少一半以上。",
            "玩游戏时自动暂停截图，避免跳帧。"],
        "zh-Hant": [
            "文字記錄佔用的空間減少一半以上。",
            "玩遊戲時自動暫停截圖，避免跳幀。"]}},
    {"version": "1.0.3", "date": "2026-12-22", "items": {
        "en": [
            "Clipboard history now updates as soon as you copy something, even while the panel is open.",
            "Click an item to paste it into the window you were using. If DeskMemory can't confirm the target window, it only copies the item so you can paste it yourself.",
            "On Windows and Mac, you can now change or turn off each clipboard shortcut in Settings."],
        "zh-Hans": [
            "打开剪贴板面板时，新复制的内容也会立即显示。",
            "点击一条记录，会粘贴到你刚才使用的窗口。如果无法确认是哪个窗口，就只复制内容，方便你自己粘贴。",
            "Windows 和 Mac 都可以在设置里单独修改或关闭每个剪贴板快捷键。"],
        "zh-Hant": [
            "開啟剪貼簿面板時，新複製的內容也會立即顯示。",
            "點選一筆記錄，就會貼到你剛才使用的視窗。如果無法確認是哪個視窗，就只複製內容，方便你自己貼上。",
            "Windows 和 Mac 都可以在設定中個別修改或關閉每個剪貼簿快速鍵。"]}},
    {"version": "1.0.2", "date": "2026-12-21", "items": {
        "en": [
            "Online sends the text you confirm to Gemini, which may run several Google searches. A sourced answer costs 20 Credits per distinct query in the final result, including AI use. Without usable sources, only AI use is charged.",
            "Low on Credits? Your unfinished step pauses. After a refresh or top-up, choose Continue once your balance is verified. Progress is encrypted on this computer and can be resumed for up to 35 days.",
            "Found on screen picks up emails and messages you haven't answered, things you said you'd do, and upcoming deadlines.",
            "Small Chinese text on screen is much easier to find, search is faster, and screenshots take less computing power.",
            "New picture quality option: choose “Smaller” and the screenshots that are kept take about half the space, with text still readable.",
            "Google Drive backups retry temporary connection errors. A problem removing an older copy no longer marks a saved backup as failed.",
            "Our updated privacy policy explains suggested questions, encrypted progress and usage alerts. Cost alerts use an account code and exclude your questions and answers."],
        "zh-Hans": [
            "Online 会把你确认的搜索词发给 Gemini，可能触发多次 Google 搜索。有可用来源时按最终结果中的不同搜索词计费，每个 20 点，已含 AI 用量。没有可用来源时只扣 AI 用量。",
            "点数不足时，未完成的步骤会暂停。点数重置或加购后，确认余额足够即可点击「继续」。进度在本机加密保存，可在 35 天内继续。",
            "「屏幕上发现」会找出没回复的邮件和消息、你答应过的事，以及快到的期限。",
            "屏幕上的小字中文更容易搜到，搜索更快，处理截图也更省电脑性能。",
            "新增图片清晰度选项：选「省空间」，保留下来的截图占用约为一半，文字仍然看得清。",
            "Google Drive 备份遇到临时网络问题会自动重试。新备份保存成功后，清理旧副本出错会单独记录。",
            "隐私政策补充了推荐问题、暂停进度和用量提醒的说明。成本提醒使用账号代号，不含提问和回答。"],
        "zh-Hant": [
            "Online 會把你確認的搜尋詞傳送給 Gemini，可能觸發多次 Google 搜尋。有可用來源時依最終結果中的不同搜尋詞計費，每個 20 點，已含 AI 用量。沒有可用來源時只扣 AI 用量。",
            "點數不足時，尚未完成的步驟會暫停。點數重設或加購後，確認餘額足夠即可點選「繼續」。進度在本機加密儲存，可在 35 天內繼續。",
            "「螢幕上發現」會找出沒回覆的郵件和訊息、你答應過的事，以及快到的期限。",
            "螢幕上的小字中文更容易搜到，搜尋更快，處理截圖也更省電腦效能。",
            "新增圖片清晰度選項：選「省空間」，保留下來的截圖佔用約為一半，文字仍然看得清。",
            "Google Drive 備份遇到暫時的網路問題會自動重試。新備份儲存成功後，清理舊副本的錯誤會單獨記錄。",
            "隱私權政策補充了推薦問題、暫停進度和用量提醒的說明。成本提醒使用帳號代碼，不含提問和回答。"]}},
    {"version": "1.0.1", "date": "2026-12-20", "items": {
        "en": [
            "Smart storage saves space when only part of the screen changes. You can still adjust capture and cleanup intervals.",
            "Ask AI and Chats share an Online button that remembers your web search preference. Review the query before each search.",
            "Manage recording from Privacy. The default pause shortcut is now Alt+Shift+P on Windows and Option+Shift+P on Mac."],
        "zh-Hans": [
            "智能存储在画面局部变化时节省空间，可按需调整截图间隔和清理周期。",
            "顶栏「问 AI」和「对话」共用 Online 按钮，记住你的联网搜索偏好，每次搜索前都能确认搜索词。",
            "可在「隐私」中管理本机记录。暂停录制的默认快捷键更新为 Windows 上的 Alt+Shift+P 和 Mac 上的 Option+Shift+P。"],
        "zh-Hant": [
            "智慧儲存在畫面局部變化時節省空間，可依需求調整擷取間隔和清理週期。",
            "頂欄「問 AI」和「對話」共用 Online 按鈕，記住你的連網搜尋偏好，每次搜尋前都能確認搜尋詞。",
            "可在「隱私」中管理本機記錄。暫停錄製的預設快捷鍵更新為 Windows 上的 Alt+Shift+P 和 Mac 上的 Option+Shift+P。"]}},
    {"version": "1.0.0", "date": "2026-12-19", "items": {
        "en": [
            "Pair your computer with the DeskMemory iPhone app from the new iPhone tab. Use Google Drive to send files both ways and search synced records offline on your phone.",
            "The privacy policy explains how to delete your account on iPhone and what Ask AI shares with model providers."],
        "zh-Hans": [
            "在侧栏的「iPhone」中配对 DeskMemory 手机端。通过 Google Drive 双向传文件，已同步的记录可在手机上离线搜索。",
            "隐私政策补充了 iPhone 删除账号的步骤，以及「问 AI」会发送给模型服务商的内容。"],
        "zh-Hant": [
            "在側欄的「iPhone」中配對 DeskMemory 手機版。透過 Google Drive 雙向傳送檔案，已同步的記錄可在手機上離線搜尋。",
            "隱私權政策補充了 iPhone 刪除帳號的步驟，以及「問 AI」會傳送給模型服務商的內容。"]}},
    {"version": "0.3.3", "date": "2026-12-18", "items": {
        "en": ["On Mac, the first recording setup now lets you open DeskMemory in the background at login. The option is selected by default. Existing settings stay unchanged."],
        "zh-Hans": ["Mac 首次设置录制时，默认勾选登录后在后台启动 DeskMemory。可以取消勾选，已有用户的设置保持不变。"],
        "zh-Hant": ["Mac 首次設定錄製時，預設勾選登入後在背景啟動 DeskMemory。可以取消勾選，現有使用者的設定維持不變。"]}},
    {"version": "0.3.2", "date": "2026-12-18", "items": {
        "en": [
            "Drag Clipboard by its title bar on Windows. Its own white taskbar icon brings it back into view.",
            "Track storage cleanup while browsing other pages. Plan changes show today’s payment and any credit left over.",
            "The startup animation now finishes before the scroll bar appears. Favorites, Gallery and Files have more room for your content.",
            "In narrow windows, search stays above your profile. Chats show elapsed time and what DeskMemory is looking up."],
        "zh-Hans": [
            "在 Windows 上，拖动标题栏即可移动剪贴板。点击任务栏里独立的白底剪贴板图标就能切回来。",
            "释放空间时可切换页面并查看进度。变更套餐时可查看本次应付和剩余抵扣金额。",
            "启动动画结束后才显示滚动条。收藏、截图库和文件页去掉了重复标题。",
            "窗口变窄时，搜索栏始终在头像上方。聊天时可以看到已用时间和正在查找的内容类型。"],
        "zh-Hant": [
            "在 Windows 上，拖曳標題列即可移動剪貼簿。點選工作列中獨立的白底剪貼簿圖示就能切回來。",
            "釋放空間時可切換頁面並查看進度。變更方案時可查看本次應付和剩餘折抵金額。",
            "啟動動畫結束後才顯示捲軸。收藏、截圖庫和檔案頁移除了重複標題。",
            "視窗變窄時，搜尋列始終在頭像上方。聊天時可以看到經過的時間和正在搜尋的內容類型。"]}},
    {"version": "0.3.1", "date": "2026-12-18", "items": {
        "en": [
            "App icons help you spot familiar apps in Today, Timeline, and Week. Clipboard history also shows where each item came from.",
            "Press Enter to send a code, sign in, or set a password. You can now scroll through long to-do details in smaller windows.",
            "Review your Pro credit before upgrading to Max and resume a payment that needs verification."],
        "zh-Hans": [
            "今天、时间线和本周新增应用图标，剪贴板历史也会显示内容来源。",
            "按回车即可发送验证码、登录或设置密码。小窗口里也能滚动查看完整的待办详情。",
            "升级到 Max 前可查看 Pro 抵扣金额，需要验证时可继续付款。"],
        "zh-Hant": [
            "今天、時間軸和本週新增應用程式圖示，剪貼簿記錄也會顯示內容來源。",
            "按 Enter 即可傳送驗證碼、登入或設定密碼。小視窗裡也能捲動查看完整的待辦詳情。",
            "升級至 Max 前可查看 Pro 折抵金額，需要驗證時可繼續付款。"]}},
    {"version": "0.3.0", "date": "2026-12-15", "items": {
        "en": ["DeskMemory is now open to everyone: sign up with email or Google.",
               "New screenshot tool: press Alt+Shift+S, click a window or drag an area, and mark it up with a pen, highlighter, shapes, arrows, mosaic or text. It’s copied to the clipboard and kept in the Gallery under My screenshots."],
        "zh-Hans": ["DeskMemory 正式上线：现在所有人都可以用邮箱或 Google 账号注册。",
                    "新增截图：按 Alt+Shift+S，单击窗口或拖选区域，可用画笔、荧光笔、形状、箭头、马赛克和文字标注。截图自动复制到剪贴板，并保存在截图库的「我的截图」里。"],
        "zh-Hant": ["DeskMemory 正式上線：現在所有人都可以用信箱或 Google 帳號註冊。",
                    "新增截圖：按 Alt+Shift+S，單擊視窗或拖曳選取區域，可用畫筆、螢光筆、形狀、箭頭、馬賽克和文字標註。截圖自動複製到剪貼簿，並保存在截圖庫的「我的截圖」裡。"]}},
    {"version": "0.3.0-beta.3", "date": "2026-12-14", "items": {
        "en": [
            "The first-month Pro price now shows before you sign in.",
            "Mac: DeskMemory can open at login, and Open / Show in folder use Finder.",
            "Stability and account security improvements.",
        ],
        "zh-Hans": [
            "未登录时也能看到 Pro 首月优惠价。",
            "Mac：支持开机自动启动，「打开文件夹」等按钮会在 Finder 中打开。",
            "提升了稳定性和账户安全。",
        ],
        "zh-Hant": [
            "未登入時也能看到 Pro 首月優惠價。",
            "Mac：支援開機自動啟動，「打開資料夾」等按鈕會在 Finder 中開啟。",
            "提升了穩定性和帳戶安全。",
        ],
    }},
    {"version": "0.3.0-beta.2", "date": "2026-12-14", "items": {
        "en": [
            "You can now restore a local backup with your recovery code even if Windows cannot read your saved sign-in.",
            "The AI summary refresh countdown now starts at 60 seconds instead of occasionally showing 61.",
        ],
        "zh-Hans": [
            "即使 Windows 无法读取登录信息，也能用恢复码还原本地备份。",
            "修复了 AI 小结刷新倒计时偶尔从 61 秒开始的问题，现在从 60 秒开始。",
        ],
        "zh-Hant": [
            "即使 Windows 無法讀取登入資訊，也能用復原碼還原本機備份。",
            "修正了 AI 摘要更新倒數偶爾從 61 秒開始的問題，現在從 60 秒開始。",
        ],
    }},
    {"version": "0.3.0-beta.1", "date": "2026-12-14", "items": {
        "en": [
            "First beta. Thank you for helping us test!",
            "A Windows installer: choose English, Simplified or Traditional Chinese, where to install and which shortcuts; it adds Microsoft Edge WebView2 if your PC needs it.",
            "Accounts: sign in with Google or email and password. After 10 minutes of total use, new users can claim 1,000 free Credits and AI organization while signed in. Both last 30 days from the claim.",
            "Plans: Pro and Max, monthly or yearly, and Credit packs that never expire. Auto picks a suitable AI model for each question.",
            "To-dos work like iPhone Reminders: lists, dates and times, repeat, subtasks and reminders, and the AI can suggest to-dos from your screen.",
            "New pages: Week, Favorites, Files and a Timeline with Simple and Details views. Upload your own pictures and files to search them too.",
            "Encrypted cloud backup to your Google Drive, and restore or merge your memory on another PC.",
            "Quick Search: Alt+Shift+M opens a small search bar from anywhere.",
            "Privacy: private browser windows aren't recorded by default, adult and similar sites stay out of AI summaries, and an app lock with a PIN or Windows Hello.",
            "Dark mode, text size, your own shortcuts and Ctrl+K, automatic clean-up, and a beta update channel.",
        ],
        "zh-Hans": [
            "第一个 Beta 测试版，谢谢你帮我们测试！",
            "Windows 安装程序：可选英文、简体或繁体中文，自选安装位置和快捷方式；电脑缺少 Microsoft Edge WebView2 时会自动补装。",
            "账号：可用 Google 或邮箱密码登录。新用户累计使用满 10 分钟，登录后可手动领取 1,000 点和 AI 整理体验，领取后 30 天有效。",
            "套餐：Pro 和 Max，可按月或按年订阅，另有永久有效的点数包。「自动」会为每个问题选择合适的 AI 模型。",
            "待办像 iPhone 提醒事项：清单、日期时间、重复、子任务和提醒，AI 还能从屏幕内容中建议待办。",
            "新页面：本周、收藏、文件，时间线分「简洁」和「详细」两种视图。可以上传自己的图片和文件，一起搜索。",
            "加密云备份到你的 Google 云端硬盘，换电脑时可以恢复或合并记忆。",
            "快速搜索：在任何地方按 Alt+Shift+M 打开小搜索栏。",
            "隐私：默认不录制无痕浏览窗口，成人等敏感网站不会写进 AI 小结；新增 PIN 或 Windows Hello 应用锁。",
            "深色模式、字号调节、自定义快捷键和 Ctrl+K、自动清理，以及 Beta 更新通道。",
        ],
        "zh-Hant": [
            "第一個 Beta 測試版，謝謝你幫我們測試！",
            "Windows 安裝程式：可選英文、簡體或繁體中文，自選安裝位置和捷徑；電腦缺少 Microsoft Edge WebView2 時會自動補裝。",
            "帳號：可用 Google 或電子郵件密碼登入。新用戶累計使用滿 10 分鐘，登入後可手動領取 1,000 點和 AI 整理體驗，領取後 30 天有效。",
            "方案：Pro 和 Max，可按月或按年訂閱，另有永久有效的點數包。「自動」會為每個問題選擇合適的 AI 模型。",
            "待辦像 iPhone 提醒事項：清單、日期時間、重複、子任務和提醒，AI 還能從畫面內容中建議待辦。",
            "新頁面：本週、收藏、檔案，時間軸分「簡潔」和「詳細」兩種檢視。可以上傳自己的圖片和檔案，一起搜尋。",
            "加密雲端備份到你的 Google 雲端硬碟，換電腦時可以還原或合併記憶。",
            "快速搜尋：在任何地方按 Alt+Shift+M 開啟小搜尋列。",
            "隱私：預設不錄製無痕瀏覽視窗，成人等敏感網站不會寫進 AI 小結；新增 PIN 或 Windows Hello 應用程式鎖。",
            "深色模式、字級調整、自訂快速鍵和 Ctrl+K、自動清理，以及 Beta 更新通道。",
        ],
    }},
    {"version": "0.2.0", "date": "2026-12-08", "items": {
        "en": [
            "A new look: the window is one piece with its own title bar, and the desktop icon is the little brain.",
            "Chats: every conversation with Ask is kept; answers type out, can be read aloud, and you can pick the model or attach a file.",
            "A short welcome the first time you open the app, and a little brain that lives in the bottom-left corner.",
            "Settings is its own place: General, Account & security, Subscription, Help, and this update log.",
            "Safe mode can be switched from the tray icon or Settings; a blue shield shows while it's on.",
            "Timeline search: find a word in one day, including words that were inside the screens.",
            "To-dos: no more duplicates, deleted ones stay deleted, and the app never records its own window.",
            "The weekly report draft is always there, with a reason when it can't be written yet.",
            "And a small secret: try dragging the little brain.",
        ],
        "zh-Hans": [
            "全新外观：窗口和标题栏融为一体，桌面图标换成了小脑袋。",
            "对话（Chats）：每次问答都会保存；回答逐字出现、可以朗读，还能选模型、加附件。",
            "第一次打开时有一段欢迎动画，之后小脑袋会住在左下角。",
            "设置独立成一个区域：通用、账号与安全、订阅、帮助，还有这份更新日志。",
            "安全模式可以在托盘图标或设置里开关，打开时标题旁有蓝色护盾。",
            "时间线搜索：在某一天里找一个词，连屏幕里出现过的字也能搜到。",
            "待办：不再重复，删掉的不会再回来，软件也不会再录到自己的窗口。",
            "周报草稿一直显示，暂时写不了时会告诉你原因。",
            "还有一个小秘密：试试拖动左下角的小脑袋。",
        ],
        "zh-Hant": [
            "全新外觀：視窗和標題列融為一體，桌面圖示換成了小腦袋。",
            "對話（Chats）：每次問答都會保存；回答逐字出現、可以朗讀，還能選模型、加附件。",
            "第一次打開時有一段歡迎動畫，之後小腦袋會住在左下角。",
            "設定獨立成一個區域：一般、帳號與安全、訂閱、幫助，還有這份更新日誌。",
            "安全模式可以在系統匣圖示或設定裡開關，打開時標題旁有藍色護盾。",
            "時間軸搜尋：在某一天裡找一個詞，連畫面裡出現過的字也能搜到。",
            "待辦：不再重複，刪掉的不會再回來，軟體也不會再錄到自己的視窗。",
            "週報草稿一直顯示，暫時寫不了時會告訴你原因。",
            "還有一個小秘密：試試拖動左下角的小腦袋。",
        ]}},
    {"version": "0.1.0", "date": "2026-11-30", "items": {
        "en": [
            "First version: takes a screenshot when your screen changes, reads the text on it (OCR) and keeps everything encrypted on this PC.",
            "Search anything you've seen; Ask questions about your day; Today, This week, Timeline and Gallery pages.",
            "Sign in with Google; usage limits and plans.",
        ],
        "zh-Hans": [
            "第一个版本：屏幕有变化时截图，识别上面的文字（OCR），所有内容都加密保存在这台电脑上。",
            "搜索你看过的任何东西；对这一天提问（Ask）；今天、这周、时间线、图库几个页面。",
            "Google 登录；用量和套餐。",
        ],
        "zh-Hant": [
            "第一個版本：畫面有變化時截圖，辨識上面的文字（OCR），所有內容都加密保存在這台電腦上。",
            "搜尋你看過的任何東西；對這一天提問（Ask）；今天、這週、時間軸、圖庫幾個頁面。",
            "Google 登入；用量和方案。",
        ]}},
]


_BETA = re.compile(r"[-.]?(?:b|beta|rc)\.?(\d*)\s*$", re.I)


def is_beta(v: str) -> bool:
    """"0.3.0-beta.2" is a test version (a GitHub pre-release); "0.3.0" is not."""
    return bool(_BETA.search(v or ""))


def _ver(v: str) -> tuple:
    """"v0.10.2" -> (0, 10, 2, 1, 0), so 0.10 sorts after 0.9 (comparing strings would not).
    12-14: a beta comes before its own release and after the one before:
    0.2.0 < 0.3.0-beta.1 < 0.3.0-beta.2 < 0.3.0."""
    v = (v or "").strip()
    m = _BETA.search(v)
    core = v[:m.start()] if m else v
    nums = [int(x) for x in re.findall(r"\d+", core)[:3]]
    nums += [0] * (3 - len(nums))
    return (*nums, 0, int(m.group(1) or 0)) if m else (*nums, 1, 0)


def is_newer(latest: str, current: str = __version__) -> bool:
    return _ver(latest) > _ver(current)


def _get(url: str, timeout: float):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": f"DeskMemory/{__version__}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def newest_release(releases: list) -> dict | None:
    """12-14, beta channel: the highest version among the Releases, pre-releases included
    (GitHub's "latest" never points at a pre-release)."""
    ok = [r for r in releases if isinstance(r, dict) and not r.get("draft") and r.get("tag_name")]
    return max(ok, key=lambda r: _ver(str(r["tag_name"])), default=None)


def _installers(version: str) -> list[str]:
    if not re.fullmatch(r"[0-9][0-9a-zA-Z.-]*", version):
        return []
    if sys.platform == "darwin":
        return [f"DeskMemory-{version}-macos-{platform.machine()}.dmg", f"DeskMemory-{version}-macos-universal.dmg"]
    return [f"DeskMemory-{version}-windows-x64-Setup.exe", "DeskMemory-Setup.exe"]


def release_asset(rel: dict) -> dict:
    """Use the matching official release only. Never use a local preview or another OS."""
    tag = str(rel.get("tag_name") or "")
    version = tag.lstrip("vV")
    mac = sys.platform == "darwin"
    packages = _installers(version) if mac else [f"DeskMemory-{version}-windows-x64.zip"]
    assets = {a["name"]: a for a in rel.get("assets") or [] if a.get("name")}
    for name in packages:
        if name not in assets:
            continue
        base = f"{REPO_URL}/releases/download/{tag}/"
        # On Windows, 0.3.2 to 1.0.7 only know SHA256SUMS.txt. They can't install an update by themselves
        # (updater.APPLY_FLAGS), so since 1.0.8 a release has no file of that name: they offer the installer instead.
        sums = name + ".sha256" if name + ".sha256" in assets else "SHA256SUMS.txt"
        if assets[name].get("browser_download_url") != base + name:
            continue
        result = {"dmg_url" if mac else "zip_url": base + name, "zip_size": assets[name].get("size") or 0}
        if assets.get(sums, {}).get("browser_download_url") == base + sums:
            result["sums_url"] = base + sums
        # A non-updatable installation can still download the matching installer in the browser.
        for installer in _installers(version):
            if assets.get(installer, {}).get("browser_download_url") == base + installer:
                result["installer_url"] = base + installer
                break
        return result
    return {}


def fetch_latest(timeout: float = 6.0, beta: bool = False) -> dict:
    """Ask GitHub for the newest Release. Only the version number and its notes come back;
    nothing about you is sent (a plain anonymous GET). beta: test versions count too."""
    if beta or sys.platform == "darwin":
        releases = _get(f"https://api.github.com/repos/{REPO}/releases?per_page=30", timeout)
        if not beta:
            releases = [r for r in releases if not r.get("prerelease")]
        # Mac and Windows builds can ship independently.
        releases = [r for r in releases if release_asset(r)]
        rel = newest_release(releases) or {}
    else:
        rel = _get(f"https://api.github.com/repos/{REPO}/releases/latest", timeout)
        if not release_asset(rel):
            releases = _get(f"https://api.github.com/repos/{REPO}/releases?per_page=30", timeout)
            rel = newest_release([r for r in releases if not r.get("prerelease") and release_asset(r)]) or {}
    tag = str(rel.get("tag_name") or "")
    out = {"latest": tag.lstrip("vV"), "url": rel.get("html_url") or f"{REPO_URL}/releases",
           "notes": str(rel.get("body") or "")[:4000], "date": str(rel.get("published_at") or "")[:10]}
    out.update(release_asset(rel))
    return out


def check(store, force: bool = False, fetch=fetch_latest, beta: bool = False) -> dict:
    """Is there a newer version? Remembered for a day (store meta), so opening the app ten
    times doesn't ask GitHub ten times. `force`: the user pressed the button."""
    now = time.time()
    with store.lock:
        old = store.get_meta("update:last") or ""
    try:
        cached = json.loads(old) if old else None
    except ValueError:
        cached = None
    channel = sys.platform + "-" + platform.machine()
    if cached and cached.get("platform") == channel and not force and now - cached.get("at", 0) < CHECK_EVERY and bool(cached.get("beta")) == beta:
        res = cached
    else:
        try:
            res = {**(fetch(beta=True) if beta else fetch()), "at": now, "beta": beta, "platform": channel}
        except Exception as e:     # offline, GitHub down, repo still private (404)...
            res = {"error": str(e)[:200], "at": now}
        with store.lock:
            store.set_meta("update:last", json.dumps(res))
    out = {"current": __version__, "repo": REPO_URL, **res, "beta_channel": beta}
    # Recheck even cached metadata. Only offer a direct link to this release on our repo.
    version = str(out.get("latest") or "")
    if out.get("installer_url") not in [f"{REPO_URL}/releases/download/v{version}/{n}" for n in _installers(version)]:
        out.pop("installer_url", None)
    out["newer"] = bool(res.get("latest")) and is_newer(res["latest"])
    return out
