#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Utilise le python3 de l'environnement courant (ex: miniconda) plutôt que
# /usr/bin/python3, car cron a un PATH minimal qui ne le trouverait pas et
# /usr/bin/python3 n'a pas les dépendances installées par pip3 ci-dessous.
PYTHON_BIN="$(command -v python3)"

echo "=== Installation des dépendances ==="
"$PYTHON_BIN" -m pip install -r "$SCRIPT_DIR/requirements.txt"

echo ""
echo "=== Configuration ==="
if [ ! -f "$SCRIPT_DIR/.env" ]; then
    cp "$SCRIPT_DIR/.env.example" "$SCRIPT_DIR/.env"
    echo "⚠️  Fichier .env créé. Remplis-le avant de continuer :"
    echo "   nano $SCRIPT_DIR/.env"
    echo ""
fi

mkdir -p "$SCRIPT_DIR/data" "$SCRIPT_DIR/logs"

echo "=== Vérification de la commande claude (repli IA, facultatif) ==="
if ! command -v claude >/dev/null 2>&1; then
    echo "⚠️  La commande 'claude' n'est pas trouvée dans le PATH."
    echo "   Sans elle, seules les entreprises gratuites sont lues. Si elle est installée ailleurs : ai.claude_bin dans config.local.yaml."
else
    echo "✅ claude trouvé : $(command -v claude)"
fi

echo ""
echo "=== Ajout du cron job (1h00 chaque matin) ==="
CRON_CMD="0 1 * * * cd $SCRIPT_DIR && $PYTHON_BIN job_alert_bot.py >> $SCRIPT_DIR/logs/job_alert.log 2>&1"
EXISTING=$(crontab -l 2>/dev/null || true)

if echo "$EXISTING" | grep -qF "$SCRIPT_DIR/job_alert_bot.py"; then
    echo "⚠️  Un cron pour job_alert_bot.py existe déjà, ignoré."
else
    (echo "$EXISTING"; echo "$CRON_CMD") | crontab -
    echo "✅ Cron ajouté : $CRON_CMD"
fi

echo ""
echo "=== Terminé ==="
echo "Teste manuellement : $PYTHON_BIN $SCRIPT_DIR/job_alert_bot.py"
echo "Écoute des commandes Telegram en continu (facultatif) : $PYTHON_BIN $SCRIPT_DIR/job_alert_bot.py --listen"
