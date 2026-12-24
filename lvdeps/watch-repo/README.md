# Weekly dependency check

Every Monday at 05:00 UTC this repository checks the LabVIEW dependencies of all repositories in the organization, using [lvdeps](https://github.com/astemes/astemes-github-actions/tree/main/lvdeps).
Keep it private: the reports name repositories and their packages.

## Setup

1. [Create a GitHub App](https://github.com/organizations/astemes/settings/apps/new?name=astemes-dependency-watch&url=https://github.com/astemes&public=false&webhook_active=false&contents=read&issues=write) with the repository permissions **Contents: read** and **Issues: read and write**. The link fills in the form.
2. On the App's page, note the Client ID and generate a private key. Then choose **Install App** and install it on all repositories.
3. Under **Settings > Secrets and variables > Actions**, save the Client ID as the secret `LVDEPS_CLIENT_ID` and the whole content of the key file as `LVDEPS_APP_PRIVATE_KEY`. Then delete the downloaded key file.
4. Run **Dependency check** from the Actions tab and read the report in the run's summary.
5. When the report looks right, set the repository variable `LVDEPS_OPEN_ISSUES` to `true`. From then on the check opens issues in the affected repositories, and an overview issue here.

## Change what is checked

- `lvdeps.toml` leaves out repositories and accepts known problems until a date.
- `advisories` holds advisories that should not be public.
