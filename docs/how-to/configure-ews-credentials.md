# Configure Exchange / Microsoft 365 credentials

The mail backup uses [exchangelib](https://github.com/ecederstrand/exchangelib) over EWS (Exchange Web Services). Both on-premise Exchange and Microsoft 365 work; only the connection details differ.

## Microsoft 365

1. **Create an app password** (you need this even if SSO is enabled). In the M365 user portal: *My Account → Security → App passwords → Create*.
2. Fill in `.env`:

```ini
EXCHANGE_EMAIL=kpi-bot@example.com
EXCHANGE_PASSWORD=<app-password>
EXCHANGE_SERVER=outlook.office365.com
# EXCHANGE_DOMAIN is left empty for M365
```

> **Note:** Microsoft is gradually deprecating basic auth in favour of OAuth. If your tenant has basic auth disabled, you will need to use OAuth2 instead — see the [exchangelib OAuth docs](https://ecederstrand.github.io/exchangelib/#oauth) and replace the `Credentials` block in `scripts/fetch_emails_ews.py`.

## On-premise Exchange

```ini
EXCHANGE_EMAIL=kpi-bot@corp.example.com
EXCHANGE_USERNAME=corp\kpi-bot       # or sometimes just `kpi-bot`
EXCHANGE_PASSWORD=<password>
EXCHANGE_SERVER=mail.corp.example.com
EXCHANGE_DOMAIN=corp                 # NTLM domain
```

If your server has a self-signed certificate signed by your corporate CA, install the CA cert into the system trust store:

```bash
sudo cp corporate-ca.crt /usr/local/share/ca-certificates/
sudo update-ca-certificates
```

As an emergency stopgap (do **not** ship this to production), you can disable SSL verification:

```ini
EWS_DISABLE_SSL_VERIFY=true
```

## Choosing the folders to back up

`fetch_emails_ews.py` accepts `--folder NAME` to limit a run to a single folder. The pipeline orchestrator (`pipeline.py`) reads the folder names from environment variables:

```ini
MAIL_FOLDER_PRIMARY=Primary-Reports
MAIL_FOLDER_SECONDARY=Deadline-Reports
# Optional: comma-separated extras synced alongside but not parsed for KPIs.
MAIL_FOLDER_EXTRA=Corrections,Audit
```

The folder names must match the folder hierarchy in the mailbox **exactly**. To enumerate the folders your account can see:

```bash
./venv/bin/python -c "
from exchangelib import Account, Credentials, Configuration, DELEGATE
import os
acct = Account(
    primary_smtp_address=os.environ['EXCHANGE_EMAIL'],
    credentials=Credentials(os.environ.get('EXCHANGE_USERNAME', os.environ['EXCHANGE_EMAIL']), os.environ['EXCHANGE_PASSWORD']),
    config=Configuration(server=os.environ.get('EXCHANGE_SERVER', 'outlook.office365.com')),
    autodiscover=False,
    access_type=DELEGATE,
)
acct.root.refresh()
print(acct.root.tree())
"
```

## Verifying the connection

```bash
./venv/bin/python scripts/fetch_emails_ews.py --dry-run --folder Primary-Reports
```

You should see:

```
INFO  Folder Primary-Reports: 142 emails found, 142 already backed up, 0 new
```

## Troubleshooting

| Symptom                                          | Likely cause                                                       |
|--------------------------------------------------|--------------------------------------------------------------------|
| `UnauthorizedError`                              | Wrong password, or basic auth disabled on the tenant               |
| `AutoDiscoverFailed`                             | Wrong `EXCHANGE_SERVER`, or DNS not resolving                      |
| `SSLError: certificate verify failed`            | Self-signed cert without trust — install the CA or set `EWS_DISABLE_SSL_VERIFY=true` (development only) |
| `ResponseCodeError: ErrorAccessDenied`           | Mailbox permissions; the app password account does not have read access to the folder |
| Pipeline runs but `metric_*` fields are all NULL | Folder name typo, or the XLS sheet names do not match — see `XLS_SHEET_*` env vars |
