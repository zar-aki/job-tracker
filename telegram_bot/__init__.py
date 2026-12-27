"""Module 4 — communication avec l'utilisateur par Telegram.

* `telegram_bot.notify`   : envoi de messages, récapitulatif quotidien ;
* `telegram_bot.commands` : commandes /add, /remove, /list, /check (n'appelle
  que `pipeline.service` et le stockage `core.company_store`)."""
