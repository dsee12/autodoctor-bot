# FadeHost: staged migration of AutoDoctor

Free bot hosting is advertised as 256 MB RAM, 0.25 vCPU, 3 GB persistent disk under /data and no card/renewal. Confirm the actual plan, privacy, region and disk before deploying real data. This branch is for safe staging and resource testing; it is not a production deployment.

- Source: this branch of the public GitHub repository. Set the start command to `python -u fadehost-start.py`. Do not launch `main.py` directly.
- Staging runs the existing unittest suite and a synthetic photo test with no actual Telegram/Groq credentials, users, or private records. The test marker contains no sensitive information. The launcher waits until a verified migration creates /data/.migration-ready.
- This low-memory launch profile limits concurrent media decoding to one and caps photo processing at 8 megapixels. The existing default profile is unchanged. The service must not be used in production if RAM limits, disk persistence or the complete tests fail.
- After owner consent: stop old polling only AFTER new staging is ready; make SQLite backup copies of both databases, verify integrity, securely transfer those and autodoctor_media into /data, set secrets BOT_TOKEN, GROQ_API_KEY, ADMIN_TELEGRAM_ID and PLUS_STARS=99 via the provider's private environment. Never publish secrets, data, or media in Git. Verify data counts, ownership, private file permissions and payment/limit records.
- Only then create /data/.migration-ready. Verify Telegram polling and lack of concurrent pollers, database integrity, admin, PRO price, history, friend limit, and memory use. Preserve original backups and rollback path. For rollback, stop new polling first and sync newer data back before restarting Codespaces.
