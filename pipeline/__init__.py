"""Orchestration : le seul endroit qui enchaîne les modules
(découverte → récupération → adéquation → notification).

* `pipeline.service` : opérations unitaires (contrôler / ajouter une entreprise),
  utilisées par le run quotidien et par les commandes Telegram ;
* `pipeline.daily`   : run quotidien (cron) et écoute Telegram."""
