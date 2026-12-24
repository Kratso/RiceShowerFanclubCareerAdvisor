# Report receiver

A Cloudflare Worker that stores the career reports tester builds send (`gm/reporting.py`), in a
D1 database. The free plan is enough. Limits are at the top of `src/index.js`.

## Set up (once)

From this folder, signed in to your own Cloudflare account:

```powershell
npx wrangler login
npx wrangler d1 create rice-advisor-reports
```

Put the `database_id` it prints in `wrangler.toml`, then:

```powershell
npx wrangler d1 execute rice-advisor-reports --remote --file schema.sql
npx wrangler deploy
npx wrangler secret put ADMIN_TOKEN
```

`ADMIN_TOKEN` is the password for reading reports: make up a long random one and keep it out of
the repo. The Worker answers only at the domain in `routes` (`wrangler.toml`), which must be on the
same Cloudflare account; `deploy` creates its DNS record and certificate. Put that address in `REPORT_URL` in `gm/version.py` and
build a release. Until then, no build sends anything.

## Read the reports

```powershell
$env:GM_REPORT_TOKEN = "<ADMIN_TOKEN>"
py tools\pull_reports.py D:\path\to\uma-reports
```

Reports land in `<name>-<install id>` folders. To file them by tester, map the full install ids
(`npx wrangler d1 execute rice-advisor-reports --remote --command "SELECT DISTINCT install, tester FROM reports"`)
in `installs.json` in that folder: `{"<install id>": "tester-1"}`.

## Turn it off

- **Now, for everyone:** set `ACCEPTING = "false"` in `wrangler.toml` and run `npx wrangler deploy`.
  Advisors stop and ask again once a day.
- **For good:** set `TESTER_BUILD = False` in `gm/version.py` and ship a release.

## Test

```powershell
npm test                                    # the Worker alone (Node 22.5+)
py -m unittest tests.test_reporting         # from the repo root: the app and the Worker together
```
