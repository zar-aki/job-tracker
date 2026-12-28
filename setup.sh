#!/bin/bash
# Installation : dépendances, fichier .env, tâche de nuit (cron).
# Peut être relancé sans risque, par exemple après une mise à jour ou si le dossier a bougé.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== Installation des dépendances ==="
# Le python3 courant (miniconda par exemple), ou l'environnement .venv s'il a déjà été créé.
PYTHON="$(command -v python3 || true)"
if [ -x "$DIR/.venv/bin/python3" ]; then PYTHON="$DIR/.venv/bin/python3"; fi
if [ -z "$PYTHON" ] || ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo "❌ Python 3.10 ou plus récent est nécessaire (trouvé : $("${PYTHON:-false}" --version 2>/dev/null || echo aucun))."
    exit 1
fi
if ! "$PYTHON" -m pip install -r requirements.txt; then
    # Debian, Ubuntu et Raspberry Pi OS récents refusent pip en dehors d'un environnement dédié
    echo "→ Nouvel essai dans un environnement réservé au bot (.venv)"
    if ! "$PYTHON" -m venv .venv; then
        rm -rf .venv
        echo "❌ Il manque un paquet : sudo apt install python3-venv, puis relance ./setup.sh"
        exit 1
    fi
    PYTHON="$DIR/.venv/bin/python3"
    "$PYTHON" -m pip install -r requirements.txt
fi

echo ""
echo "=== Configuration ==="
if [ ! -f .env ]; then
    cp .env.example .env
    chmod 600 .env
    echo "⚠️  Fichier .env créé. Remplis-le avant de continuer :"
    echo "   nano $DIR/.env"
fi
mkdir -p data logs

echo ""
echo "=== Outils facultatifs ==="
# cron a un PATH minimal : sans leur dossier, l'IA et le navigateur seraient ignorés la nuit
CRON_PATH=""
for tool in claude node; do
    if found="$(command -v "$tool")"; then
        echo "✅ $tool trouvé : $found"
        folder="$(dirname "$found")"
        case ":$CRON_PATH:" in *":$folder:"*) ;; *) CRON_PATH="$CRON_PATH$folder:" ;; esac
    elif [ "$tool" = claude ]; then
        echo "⚠️  'claude' introuvable : seules les entreprises gratuites seront lues."
        echo "   S'il est installé ailleurs : ai.claude_bin dans config.local.yaml."
    else
        echo "⚠️  'node' introuvable : pas d'apprentissage par navigateur (voir README)."
    fi
done
CRON_PATH="$CRON_PATH/usr/local/bin:/usr/bin:/bin"

echo ""
echo "=== Tâche de nuit (cron) ==="
if ! command -v crontab >/dev/null; then
    echo "❌ 'crontab' introuvable : installe cron (sudo apt install cron), puis relance ./setup.sh"
    exit 1
fi
CURRENT="$(crontab -l 2>/dev/null || true)"
# Lignes déjà posées pour ce dossier (toutes les écritures passées) : remplacées par une seule,
# à la même heure. En avoir deux enverrait chaque offre en double.
is_mine() { awk -v dir="$DIR" '
    /^[[:space:]]*#/ || !/job_alert_bot\.py/ || /--listen/ { next }
    index($0, "cd " dir " ") || index($0, "cd \"" dir "\" ") || index($0, dir "/job_alert_bot.py")' ; }
MINE="$(is_mine <<<"$CURRENT")"
WHEN="$(head -n1 <<<"$MINE" | awk '/^@/ { print $1; next } NF { print $1, $2, $3, $4, $5 }')"
WHEN="${WHEN:-0 1 * * *}"
COMMAND="cd \"$DIR\" && PATH=\"$CRON_PATH\" \"$PYTHON\" job_alert_bot.py >> logs/job_alert.log 2>&1"
OTHERS="$CURRENT"
if [ -n "$MINE" ]; then OTHERS="$(grep -vxF "$MINE" <<<"$CURRENT" || true)"; fi
printf '%s\n' ${OTHERS:+"$OTHERS"} "$WHEN ${COMMAND//%/\\%}" | crontab -
echo "✅ Une seule tâche, à l'horaire « $WHEN » (minute heure jour mois jour-de-semaine)"

echo ""
echo "=== Terminé ==="
BOT="\"$PYTHON\" \"$DIR/job_alert_bot.py\""
echo "Essai sans rien envoyer : $BOT --dry-run --no-ai"
echo "Première nuit dès maintenant : $BOT"
echo "Commandes Telegram en continu (facultatif) : $BOT --listen"
