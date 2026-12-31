# career-site-alarm

Watches the job lists on employers' own career sites and puts a notice in your inbox when a
role that fits your titles and towns appears.

You choose the employers. Three times each weekday, the alarm reads each one's public job
list, compares it with the last one, and tells you what's new. It runs on your Windows PC.

**Credit.** Designed and directed by Jason Miller. Built with Claude Code.

## Read this first

**You're responsible for which sites you add.** Before you add an employer, read its
`robots.txt` and its site terms. If the terms ban automated access, leave it out. The alarm
checks `robots.txt` for you, but it can't read terms.

The release comes with no employers, on purpose.

## What a notice looks like

```text
Subject: Site alarm: 2 new (Example Gardens, Acme Parks)

TITLE MATCH

Example Gardens: Head Gardener
  Location: Springfield, IL
  Posted: 2026-12-21
  Pay: $52,000 - $61,000
  Link: https://jobs.example.org/77

WORTH A GLANCE

Acme Parks: Director, City Parks
  Location: Remote, USA
  Posted: not stated
  Pay: not listed
  Link: https://parks.example.com/jobs/12

STATUS

6 of 6 checked.
```

| When | What you get |
|---|---|
| First read of an employer | One "Open now" list of the roles that fit |
| 8:45 AM and 12:30 PM, weekdays | A notice only if there's a new role or a new problem |
| 4:00 PM, weekdays | A notice every time, so silence means something is wrong |

Times are in your PC's own time zone. If the PC was off or asleep, the most recent missed
check runs when it's back.

## How it treats the sites

- It reads `robots.txt` first, once a day for each site, and skips any address it disallows.
- It makes one request at a time, at least 5 seconds apart for each site, or longer if
  `robots.txt` asks for it.
- It never signs in, sends a form, or keeps cookies. It names itself in every request.
- **A refusal stops it.** After a 403, a 429, or a bot check, that employer isn't read again
  until you look into it and clear it yourself. It never retries or works around a refusal.
- It never contacts LinkedIn, Indeed, Glassdoor, ZipRecruiter, governmentjobs.com, or the
  SmartRecruiters API, even if you add them. You can add your own names to that list.

## What you need

- Windows 11. It hasn't been tested on Windows 10.
- Python 3.15 or later, from [python.org](https://www.python.org/downloads/windows/). Older
  versions can misread `robots.txt`, so the alarm won't start on them. It uses no other
  packages.
- A mailbox that allows IMAP with a password. Many providers need an app password. A
  provider that allows only OAuth sign-in for IMAP won't work.

## Set up

**1. Put this folder where it will stay.** The scheduled task points to it.

**2. Create the data folder.** Open PowerShell in this folder and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\setup_local.ps1
```

It makes `%LOCALAPPDATA%\career-site-alarm`, with a Python environment and a copy of the
example config. Running it again keeps your config.

**3. Edit your config.** Notes in the file explain each setting.

```powershell
notepad "$env:LOCALAPPDATA\career-site-alarm\site_alarm.toml"
```

**4. Store your mailbox password in Windows Credential Manager.** Use your own address.
Windows asks for the password, so it's never in a file or in this command.

```powershell
cmdkey /generic:career-site-alarm /user:you@example.org /pass
```

**5. Send yourself a test notice.** It should arrive unread.

```powershell
.\alarm.cmd send-test
```

**6. Add an employer.** This shows its `robots.txt` and whether its list is allowed:

```powershell
.\alarm.cmd add-check "Example Gardens" https://jobs.example.org/v1/boards/examplegardens/jobs
```

Read its terms too. Then add it to your config with that day's date in `approved`. An
employer without a date isn't read.

**7. Try it without sending anything.**

```powershell
.\alarm.cmd run --dry
```

This reads the sites and prints the notice. It also prints near misses, which help you
adjust your title words.

**8. Schedule it.** The first command shows the exact task and creates nothing. The second
creates it.

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\create_task.ps1
```

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\create_task.ps1 -Create
```

The task runs only while you're signed in to Windows.

## Which hiring systems it reads

`reader` in the config names the employer's hiring system. To find it, look at the address
of the employer's job list or of its **Apply** button.

| `reader` | What it reads | Address looks like |
|---|---|---|
| `greenhouse` | Greenhouse's public job feed | `https://boards-api.greenhouse.io/v1/boards/NAME/jobs` |
| `ashby` | Ashby's public job feed | `https://api.ashbyhq.com/posting-api/job-board/NAME` |
| `pinpoint` | Pinpoint's RSS feed | `https://NAME.pinpointhq.com/jobs.rss` |
| `workday` | A Workday sitemap | `https://NAME.wd5.myworkdayjobs.com/SITE/siteMap.xml` |
| `avature` | An Avature sitemap | `https://jobs.example.com/Careers/sitemap.xml` |
| `radancy` | A Radancy (TalentBrew) sitemap | `https://jobs.example.com/sitemap.xml` |
| `successfactors` | An SAP SuccessFactors sitemap | `https://careers.example.com/sitemap.xml` |
| `career_pages` | A career-pages.com sitemap | `https://NAME.career-pages.com/sitemap.xml` |
| `paylocity` | A Paylocity job list | `https://recruiting.paylocity.com/recruiting/jobs/All/CODE/NAME` |
| `jazzhr` | A JazzHR job list | `https://NAME.applytojob.com/apply` |
| `jazzhr_widget` | An employer's own page with JazzHR's job list on it | the page's address |
| `yello` | A Yello job board | `https://NAME.recsolu.com/job_boards/CODE` |
| `phenom` | A Phenom search page, first page only | the search address, with `{words}` for the search words |

These are other companies' products. This tool isn't connected with them, and they can
change their pages at any time. When a list can't be read, the notice says so.

## Commands

| Command | What it does |
|---|---|
| `.\alarm.cmd status` | Recent checks, stopped employers, and problems |
| `.\alarm.cmd run` | A check right now |
| `.\alarm.cmd run --dry` | The same, but it prints the notice and sends nothing |
| `.\alarm.cmd clear "NAME"` | Lets a stopped employer be read again |
| `.\alarm.cmd add-check "NAME" ADDRESS` | Shows a site's `robots.txt` |
| `.\alarm.cmd send-test` | Sends a test notice |

## Connect it to Job Watch (optional)

[Job Watch](https://github.com/JasonIanMiller/job-watch) is a separate tool, also designed and
directed by Jason Miller. It searches for jobs on a schedule through a job-search service. If you
run both, the alarm can tell you when Job Watch already has a role:

```text
  Note: Already in Job Watch as W0042, Open.
```

This isn't built in, because it needs the other tool. Adding it takes one new file and two
small edits. The alarm only reads the list that Job Watch keeps on your PC. It never changes it.

**1. Create `sitealarm\job_watch.py`** with this in it:

```python
"""Says when Job Watch already has a role. Reads Job Watch's list and never changes it."""

import csv
import io
import os
from pathlib import Path

from .paths import read_once
from .text import company_key, words

FEED = Path(os.environ["LOCALAPPDATA"]) / "job-watch" / "feed" / "job_watch_feed.csv"


def note(employer: str, *titles: str) -> str:
    wanted = {words(title) for title in titles}
    try:
        text = read_once(FEED).decode("utf-8-sig")
        for row in csv.DictReader(io.StringIO(text, newline="")):
            if company_key(row["Company"]) == company_key(employer) and words(row["Title"]) in wanted:
                return f"Already in Job Watch as {row['Watch ID']}, {row['State']}."
    except (OSError, ValueError, KeyError, csv.Error):
        pass                              # no list, or one that can't be read: go on without it
    return ""
```

**2. In `sitealarm\check.py`, change the line `from . import notice`** to:

```python
from . import job_watch, notice
```

**3. In the same file, find the line `kept.append(choice)`** and put these three lines right
above it, starting in the same column:

```python
            already = job_watch.note(employer.name, choice.title, job.title)
            if already:
                choice.notes.append(already)
```

Things to know:

- **The employer's name and the title have to match** what Job Watch has. Capitals,
  punctuation, and endings such as "Inc." don't matter.
- **If the list is missing or can't be read,** roles are sent without the note, and nothing
  tells you.
- **Each role is looked up once,** when the alarm first finds it.
- **`FEED` is where Job Watch keeps its list** unless you moved its data folder. Another
  tool's list works too, if it's a CSV file with the columns `Watch ID`, `State`, `Company`,
  and `Title`.

## Safety and privacy

- **Your mailbox:** the alarm adds its own notice to your inbox. It can't read, move, or
  delete mail, and it can't send mail to anyone.
- **Your password** stays in Windows Credential Manager. It's read when a notice goes out,
  and is never logged or saved.
- **On your PC:** the config, a small database, and a log are in
  `%LOCALAPPDATA%\career-site-alarm`. The alarm won't use a OneDrive, Google Drive, or
  Dropbox folder for them.
- **On the network:** it contacts only the employers you list and your mail server. Each
  employer's site can see your IP address and the alarm's name.
- **Text from job pages isn't trusted.** It's cleaned, so a posting can't add a fake section
  or header to a notice.

## Limits

- Locations are US only: the towns you list, and remote US roles.
- It matches whole words in titles. It can't judge whether a job is a good fit.
- If a site doesn't give a location, or names your town without its state, the role is listed
  and the notice says so.
- Some lists name only the first of a role's places, so a role that's also open in your town
  can be left out. If an employer's list does that, turn on `first_place_only` for it. The
  notes in the config say when not to.
- If one employer has more than 20 new roles that fit, you get a count and a link.
- The bot-check test looks for known signs, so a new kind could be reported as a page that
  can't be read.
- The three check times are fixed in the code, in two places: `sitealarm\schedule.py` and
  `tools\create_task.ps1`.

## What was tested

On December 29, 2026, on Windows 11 with Python 3.15.3:

- **This folder's 205 tests**, which use made-up employers and a pretend web and mailbox.
  Any attempt to use the network fails the test. They cover every reader, refusals,
  timeouts, broken lists, missed checks, failed deliveries, and mistakes in the config.
  They also pass in four other time zones.
- **The whole program** against a made-up site and mailbox on the same PC, over encrypted
  connections. Only the password lookup was replaced.
- **Setup** in a temporary folder, and the scheduled task's definition, which Windows
  accepted. The task wasn't created.
- **The Job Watch steps**, followed on a copy of this folder. The lists were made up, and one
  was written by Job Watch's own code. The two tools weren't run together.

**Not tested with this public copy:** any real employer's site, a real mailbox, a password
stored with the command above, the scheduled task running on its own, and Windows 10.

Run the tests with:

```powershell
& "$env:LOCALAPPDATA\career-site-alarm\venv\Scripts\python.exe" -B -m unittest discover -s tests -t .
```

## Remove it

```powershell
Unregister-ScheduledTask -TaskName career-site-alarm
```

```powershell
cmdkey /delete:career-site-alarm
```

Then delete `%LOCALAPPDATA%\career-site-alarm` and this folder. Notices stay in your inbox.

## License

MIT. See [LICENSE](LICENSE).
