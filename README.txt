MAIL POPUP
==========
A small window that pops up in the corner of your screen when you log in to your
computer (or whenever you open it) and lists your important unread emails.
Click an email to open it in your browser.


WHAT YOU NEED
-------------
* Python 3.9 or newer: https://www.python.org/downloads/
    Windows: tick "Add python.exe to PATH" in the installer.
    Mac:     use the python.org installer (it includes the window toolkit the popup needs).
    Linux:   also install Tkinter, e.g.  sudo apt install python3-tk
* An email account that allows IMAP sign-in with an app password:
  Gmail (personal), iCloud, Yahoo, AOL, Fastmail, Zoho, and most other providers.
  (Outlook.com / Hotmail don't work yet - see "Not supported yet" below.)


SETUP (about 3 minutes)
-----------------------
1. Put this folder somewhere permanent, e.g. your home folder (not Downloads).
   The login entry points at this folder, so if you move it later, run setup again.

2. Make an app password for your email. Setup shows you the right link, but here they are:
     Gmail:  turn on 2-Step Verification, then go to https://myaccount.google.com/apppasswords
     iCloud: https://account.apple.com > Sign-In and Security > App-Specific Passwords
     Yahoo:  https://login.yahoo.com/account/security > Generate app password

3. Run setup:
     Windows: double-click  Setup-Windows.bat
     Mac:     right-click   Setup-Mac.command > Open  (macOS asks you to confirm the first time)
     Linux:   python3 -m pip install --user keyring
              python3 mail_popup.py --setup

4. Answer the questions and say yes to
   "Show the popup automatically every time you log in to your computer?"

Done. Next time you log in, the popup shows up by itself.

To check your mail right now:
     Windows: double-click  Check-Mail.pyw
     Mac/Linux: python3 mail_popup.py

Just want to see what it looks like first?  python mail_popup.py --demo


WHAT COUNTS AS "IMPORTANT"
--------------------------
Every unread email from the last 3 days gets points:

   +5  from one of your VIP senders
   +4  starred / flagged
   +3  Gmail marked it important
   +2  for each urgent word in the subject, up to 2 words
       (urgent, ASAP, deadline, invoice, interview, contract ...)
   +2  written by a real person to you
       (+1 more if you're in the To line, +1 more if it's a reply in a conversation)
   +1  the sender marked it high priority
   -3  newsletter or mailing list
   -2  no-reply address   (-1 for other automatic senders like notifications@, billing@)
   -4  in Gmail's Promotions, Social or Forums tab

Emails with 3 or more points show up. The coloured bar shows how important:
red = 7+, amber = 4-6, blue = 3. VIP and starred emails always show; muted senders never do.

To see how every recent email scored (handy for tuning):
   python mail_popup.py --list


SETTINGS
--------
Setup creates config.json in this folder. Open it with any text editor (Notepad, TextEdit).

  vip_senders            e.g. ["boss@work.com", "@school.edu.au", "Mum"]
                         full addresses, whole domains, or part of the sender's name
  muted_senders          same format; these never show
  urgent_keywords        words in a subject that bump an email up
  days_back              how many days back to look (default 3)
  min_score              points needed to show (default 3; lower = more emails)
  max_shown              how many emails fit in the popup (default 5)
  only_unread            true = only unread emails
  theme                  "dark" or "light"
  position               "auto", "bottom-right", "top-right", "bottom-left" or "top-left"
  auto_close_seconds     close the popup by itself after this many seconds (0 = stays open)
  show_when_empty        false = at login, only pop up when something is important
  empty_close_seconds    how long "You're all caught up" stays (default 6)
  startup_delay_seconds  wait this long after login before checking
  my_other_addresses     other addresses of yours that arrive in this inbox
  folder                 mailbox to check (default "INBOX")
  webmail_url            where "Open inbox" goes (filled in for common providers)

Changes take effect the next time the popup opens.


ALL COMMANDS
------------
  python mail_popup.py                      check now and show the popup
  python mail_popup.py --demo               preview with sample emails (no account needed)
  python mail_popup.py --setup              set up, or change account / app password
  python mail_popup.py --list               print every recent email with its score
  python mail_popup.py --install-startup    open at login
  python mail_popup.py --uninstall-startup  stop opening at login
On Mac and Linux type python3 instead of python.


PRIVACY
-------
* Your mailbox is opened read-only: nothing is deleted, moved or marked as read.
* The app password is kept in your system's password store (Windows Credential Manager,
  macOS Keychain, or your Linux keyring). If that isn't available, setup offers to save
  it in config.json instead - in that case don't share that file.
* Nothing is sent anywhere except to your own email provider.
* To remove Mail Popup: run --uninstall-startup, delete this folder, and revoke the
  app password in your email account's security settings.


NOT SUPPORTED YET
-----------------
* Outlook.com / Hotmail / Live addresses: Microsoft switched off password and
  app-password sign-in for IMAP in September 2024. These need a Microsoft sign-in
  (OAuth), which this version doesn't do.
* Google Workspace (work or school) Gmail accounts, where app passwords are blocked.


TROUBLESHOOTING
---------------
* "Couldn't sign in to your email": the app password was mistyped or revoked.
  Make a new one and run --setup again.
* "Couldn't reach your mail server": no internet yet. At login it waits about a minute
  for Wi-Fi before giving up; press "Try again" once you're online.
* Nothing appears at login on a Mac: move this folder out of Desktop, Documents or
  Downloads (macOS stops login items reading those) and run setup again.
* Too many / too few emails: run --list to see the scores, then adjust min_score,
  vip_senders, muted_senders or urgent_keywords in config.json.
* Problems are written to mail_popup.log in this folder.
