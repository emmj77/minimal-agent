"""Seed agent.db with the built-in skill tunnels (deterministic flows).

Each tunnel: name, title, description, tags, steps {n: {text, tools[], close[]}}, escalate.
close tokens: a step advances when AT LEAST ONE token appears in the tool result (OR).
A token 're:<regex>' is a regex (e.g. 're:\\d' = "a number is present"). Proofs are calibrated
on REAL GNU/Linux output (wc -l prints a bare number, grep prints the line, systemctl prints
'inactive'/'active', curl prints the HTTP status...) — not on a guess of how a command "sounds".
Run once (or after editing):  python3 -m engine.seed_tunnels
"""
from . import tunnel


TUNNELS = [
    ("git-commit", "Commit git propre",
     "Inspecter le diff, verifier le build, committer proprement.",
     "git,vcs,commit", {
         1: {"text": "voir le diff et les fichiers modifies", "tools": ["terminal"],
             "close": ["diff", "\\+\\+\\+", "---", "modified:"]},
         2: {"text": "verifier que ca compile / tests verts", "tools": ["terminal"],
             "close": ["ok", "passed", "success", "build"]},
         3: {"text": "committer", "tools": ["terminal"],
             "close": ["commit", "\\[main", "files? changed"]},
     }, False),
    ("read-log", "Lire un log et nommer l erreur",
     "Ouvrir un log, localiser la premiere erreur, nommer la cause.",
     "log,debug,erreur", {
         1: {"text": "compter les lignes du log / avoir une vue du fichier", "tools": ["terminal"],
             "close": ["re:\\d"]},                                   # wc -l -> bare number
         2: {"text": "extraire la ou les lignes d erreur", "tools": ["terminal"],
             "close": ["rror", "xception", "traceback", "failed"]},
         3: {"text": "nommer la cause de l erreur (l ecrire en note ou au terminal)",
             "tools": ["terminal", "note"],
             "close": ["cause", "note saved", "ecause"]},
     }, False),
    ("web-search", "Chercher et extraire",
     "Chercher sur le web, choisir un resultat, extraire son contenu.",
     "web,search,research", {
         1: {"text": "chercher sur le web", "tools": ["web_search"],
             "close": ["http", "re:\\d"]},
         2: {"text": "extraire la meilleure page", "tools": ["web_extract"],
             "close": ["re:.{200,}", "content", "title"]},           # real extracted text
         3: {"text": "resumer en 3 lignes et le noter", "tools": ["note"],
             "close": ["note saved"]},
     }, False),
    ("fix-test", "Corriger un test qui echoue",
     "Lancer les tests, isoler l echec, corriger, relancer, verifier.",
     "test,fix,tdd", {
         1: {"text": "lancer les tests", "tools": ["terminal"],
             "close": ["passed", "failed", "error", "ok"]},
         2: {"text": "isoler le test qui echoue", "tools": ["terminal"],
             "close": ["FAILED", "rror", "assert"]},
         3: {"text": "lire le fichier fautif", "tools": ["terminal"],
             "close": ["def ", "class ", "re:\\d"]},
         4: {"text": "corriger le fichier", "tools": ["terminal"],
             "close": ["ok", "written", "updated", "saved"]},
         5: {"text": "relancer et confirmer vert", "tools": ["terminal"],
             "close": ["passed", "ok", "all tests"]},
     }, False),
    ("write-report", "Ecrire un rapport a partir de sources",
     "Lire les sources, extraire les faits, structurer, ecrire, verifier.",
     "report,write,doc", {
         1: {"text": "lister les sources disponibles", "tools": ["terminal"],
             "close": [".md", ".txt", "re:\\d"]},
         2: {"text": "lire la premiere source", "tools": ["terminal"],
             "close": ["re:.{100,}", "#"]},
         3: {"text": "noter 3-5 faits cles", "tools": ["note"],
             "close": ["note saved"]},
         4: {"text": "ecrire le rapport dans un fichier", "tools": ["terminal"],
             "close": ["written", "saved", "created", "re:\\d"]},
         5: {"text": "verifier la taille du rapport", "tools": ["terminal"],
             "close": ["re:\\d"]},
     }, False),
    ("deploy-long", "Deploiement long en 10 etapes",
     "Tunnel long pour eprouver la profondeur: preparer, tester, servir, verifier.",
     "deploy,long,10", {
         1: {"text": "1 verifier la branche git", "tools": ["terminal"], "close": ["branch", "main"]},
         2: {"text": "2 lire la config (le champ user)", "tools": ["terminal"], "close": ["user", "config"]},
         3: {"text": "3 lancer le build", "tools": ["terminal"], "close": ["built", "ok", "success"]},
         4: {"text": "4 lancer les tests", "tools": ["terminal"], "close": ["passed", "ok"]},
         5: {"text": "5 arreter l ancien service", "tools": ["terminal"], "close": ["inactive", "stopped", "dead"]},
         6: {"text": "6 demarrer le nouveau service", "tools": ["terminal"], "close": ["active", "running", "started"]},
         7: {"text": "7 verifier que le port ecoute", "tools": ["terminal"], "close": ["LISTEN", "listen"]},
         8: {"text": "8 ping http (attendre 200)", "tools": ["terminal"], "close": ["200", "ok"]},
         9: {"text": "9 verifier les logs (pas d erreur)", "tools": ["terminal"], "close": ["re:\\d", "clean", "no error", "ok"]},
         10: {"text": "10 noter la version deployee", "tools": ["note"], "close": ["note saved"]},
     }, False),
]


def seed():
    names = []
    for name, title, desc, tags, steps, esc in TUNNELS:
        tunnel.define(name, title, desc, tags, steps, escalate=esc)
        names.append(name)
    return names


if __name__ == "__main__":
    print("seeded:", ", ".join(seed()))
