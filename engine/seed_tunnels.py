"""Seed agent.db with the built-in skill tunnels (deterministic flows).

Each tunnel: name, title, description, tags, steps {n: {text, tools[], close[]}}.
close words MUST all appear in the tool result for the step to advance (proof-carrying).
Run once (or after editing):  python3 -m engine.seed_tunnels
"""
from . import tunnel


TUNNELS = [
    ("git-commit", "Commit git propre",
     "Inspecter le diff, verifier le build, committer proprement.",
     "git,vcs,commit", {
         1: {"text": "voir le diff et les fichiers modifies", "tools": ["terminal"], "close": ["diff"]},
         2: {"text": "verifier que ca compile/tests", "tools": ["terminal"], "close": ["ok"]},
         3: {"text": "committer", "tools": ["terminal"], "close": ["commit"]},
     }),
    ("read-log", "Lire un log et nommer l erreur",
     "Ouvrir un log, localiser la premiere erreur, la nommer.",
     "log,debug,erreur", {
         1: {"text": "ouvrir le log et compter les lignes", "tools": ["terminal"], "close": ["lines"]},
         2: {"text": "extraire les erreurs", "tools": ["terminal"], "close": ["rror"]},
         3: {"text": "nommer la cause", "tools": ["terminal"], "close": ["cause"]},
     }),
    ("web-search", "Chercher et extraire",
     "Chercher sur le web, choisir un resultat, extraire son contenu.",
     "web,search,research", {
         1: {"text": "chercher", "tools": ["web_search"], "close": ["http"]},
         2: {"text": "extraire la meilleure page", "tools": ["web_extract"], "close": ["content"]},
         3: {"text": "resumer en 3 lignes", "tools": ["note"], "close": ["note saved"]},
     }),
    ("fix-test", "Corriger un test qui echoue",
     "Lancer les tests, isoler l echec, corriger, relancer, verifier.",
     "test,fix,tdd", {
         1: {"text": "lancer les tests", "tools": ["terminal"], "close": ["passed", "failed"]},
         2: {"text": "isoler le test qui echoue", "tools": ["terminal"], "close": ["FAILED"]},
         3: {"text": "lire le fichier fautif", "tools": ["read_file", "terminal"], "close": ["def "]},
         4: {"text": "corriger", "tools": ["terminal"], "close": ["ok"]},
         5: {"text": "relancer et confirmer vert", "tools": ["terminal"], "close": ["passed"]},
     }),
    ("write-report", "Ecrire un rapport a partir de sources",
     "Lire les sources, extraire les faits, structurer, ecrire, verifier.",
     "report,write,doc", {
         1: {"text": "lister les sources", "tools": ["terminal"], "close": [".md"]},
         2: {"text": "lire la 1ere source", "tools": ["read_file"], "close": ["#"]},
         3: {"text": "extraire 3-5 faits cles", "tools": ["note"], "close": ["note saved"]},
         4: {"text": "ecrire le rapport", "tools": ["terminal"], "close": ["written"]},
         5: {"text": "verifier la taille", "tools": ["terminal"], "close": ["lines"]},
     }),
    ("deploy-long", "Deploiement long en 10 etapes",
     "Tunnel long pour eprouver la profondeur: preparer, tester, servir, verifier.",
     "deploy,long,10", {
         1: {"text": "1 verifier l etat git", "tools": ["terminal"], "close": ["branch"]},
         2: {"text": "2 lire la config", "tools": ["terminal"], "close": ["user:"]},
         3: {"text": "3 lancer le build", "tools": ["terminal"], "close": ["built"]},
         4: {"text": "4 lancer les tests", "tools": ["terminal"], "close": ["passed"]},
         5: {"text": "5 arreter l ancien service", "tools": ["terminal"], "close": ["inactive"]},
         6: {"text": "6 demarrer le nouveau", "tools": ["terminal"], "close": ["active"]},
         7: {"text": "7 verifier le port", "tools": ["terminal"], "close": ["listen"]},
         8: {"text": "8 ping http", "tools": ["terminal"], "close": ["200"]},
         9: {"text": "9 verifier les logs", "tools": ["terminal"], "close": ["rror"]},
         10: {"text": "10 noter la version", "tools": ["note"], "close": ["note saved"]},
     }),
]


def seed():
    for name, title, desc, tags, steps in TUNNELS:
        tunnel.define(name, title, desc, tags, steps)
    return [t[0] for t in TUNNELS]


if __name__ == "__main__":
    print("seeded:", ", ".join(seed()))
