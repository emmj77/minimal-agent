"""Seed the three templates (project, skill, todo) into agent.db. Run once or to refresh."""
from engine import agentdb

PROJECT_TPL = """slug: my-project
name: My Project
description: One line on what this project is and what the worker should achieve.
rules:
  # write zones: the worker may ONLY write inside these dirs (and their subdirs).
  # everything else is read-only for the worker (enforced by landrun at the shell).
  write_zones:
    - ~/Documents/my-project/work
  # allow the worker to create new folders inside write_zones?
  create_folder: false
  # restrict the skills the orchestrator may offer once this project is loaded.
  # empty list = no restriction (all skills allowed).
  allowed_skills: []
  # hard limits the harness enforces on the worker shell
  network: false          # no outbound network for the worker unless true
  max_runtime_s: 120      # kill a worker command that runs longer than this
"""

SKILL_TPL = """title: short-kebab-name
description: One line: what this skill lets a worker do, and when to use it.
tags: tool1,tool2,topic
body: |
  Concrete moves, not prose. 3-6 short lines.
  - the exact commands / tools, one per line
  - the pitfall to avoid
  - how to verify it worked
"""

TODO_TPL = """worker: worker_01
project: my-project
task: One sentence: the concrete outcome expected.
skills: [1, 5]
steps:
  - text: first concrete step
    done: false
  - text: second concrete step
    done: false
validate: deleting is forbidden; to clear a target use: gio trash TARGET (never destroy).
"""

TOOLS_TPL = """id: "V000"                 # unique catalog id (V### for vision, S### shell, ...)
tool: my_tool_name         # the kebab/snake name workers call
date: "2026-01-01"
tags: [topic, shell, tool] # searchable keywords

RULES:
  enabled: true
  timeout: 120             # seconds before the harness kills it
  writable_workspace: ""   # dir the tool may write in; empty = none
  approval: none           # none | ask
  paths: read              # read | read_write

DESCRIPTION: "One line: what the tool does and when a worker should reach for it."

# COMMAND is a shell snippet run by the harness. {{arg}} placeholders are filled from ARGS.
COMMAND: |
  # exact commands, one per line; the pitfall to avoid; a self-check before returning
  echo "{{input}}"

ARGS:
  - {name: input, type: path}   # type: path | str | int | bool
"""

SPEC_TPL = """# spec.yaml — squelette UNIQUE, commun a tous les projets.
# SOCLE FIXE (sections 1..15, toujours presentes) + CUSTOM (sections specifiques, titre fige, max 10).
# Une info = une ligne = une place. Types : text (phrase courte) | arg (valeur ferme/puce) | num | enum.
project: "<nom>"
schema: "spec/1"
updated: "<AAAA-MM-JJ>"

sections:                              # SOCLE FIXE — ne bouge jamais

  1:                                   # Objet et portee
    objet: ""                          # [text] ce que le projet est, une phrase objet
    but: ""                            # [text] ce que ca doit permettre
    scope_in: []                       # [arg]  ce que le projet FAIT (un item court par puce)
    scope_out: []                      # [arg]  ce que le projet NE FAIT PAS (un item)
    utilisateurs: []                   # [arg]  qui s'en sert (un role par puce)

  2:                                   # Contexte et etat
    contexte: ""                       # [text] ce qui existe deja, pourquoi on y va
    etat: ""                           # [enum] prototype|alpha|beta|stable|gele
    dependances: []                    # [arg]  ce qui doit exister avant (un item)

  3:                                   # Buts et non-buts
    goal: []                           # [arg]  un but mesurable par puce
    non_goal: []                       # [arg]  une chose HORS scope assumee par puce

  4:                                   # Donnees et formats
    format: ""                         # [arg]  format utilise : ELF, GLB, JSON (le nom seul)
    stockage: ""                       # [arg]  ou les donnees vivent : disque, RAM, DB (le nom seul)
    schema: []                         # [arg]  un champ de donnee + type par puce (resume)
    taille: ""                         # [arg]  ordre de grandeur : ex <1Go (pas une phrase)

  5:                                   # Architecture
    composant: []                      # [arg]  une brique + son role en 2-3 mots par puce
    frontiere: []                      # [arg]  ce qui separe deux briques par puce
    flux: []                           # [arg]  brique A -> brique B par puce

  6:                                   # Interfaces
    entree: []                         # [arg]  ce qui entre + canal par puce
    sortie: []                         # [arg]  ce qui sort + canal par puce
    commande: []                       # [arg]  binaire/script + args par puce
    contrat: []                        # [arg]  signature/format d'echange par puce

  7:                                   # Exigences fonctionnelles
    fonction: []                       # [arg]  capacite observable du systeme par puce
    edge_case: []                      # [arg]  cas limite + comportement attendu par puce

  8:                                   # Exigences non-fonctionnelles
    perf: ""                           # [num]  seuil chiffre (latence, debit), vide si non mesure
    limite: ""                         # [num]  limite dure (memoire, taille), vide si non mesure
    dispo: ""                          # [arg]  niveau de disponibilite vise (le nom seul)

  9:                                   # Contraintes
    contrainte: []                     # [arg]  une contrainte imposee par puce

  10:                                  # Critere d'acceptation
    critere: []                        # [arg]  etat -> action -> resultat observable par puce
    test: []                           # [arg]  le test qui le prouve par puce

  11:                                  # Risques et pieges
    risque: []                         # [arg]  symptome -> cause par puce
    garde_fou: []                      # [arg]  ce qui empeche le risque par puce

  12:                                  # Regles et invariants
    regle: []                          # [arg]  condition -> exigence par puce
    interdit: []                       # [arg]  ce qui ne doit jamais arriver par puce

  13:                                  # Plan et reste a faire
    fait: []                           # [arg]  une chose terminee par puce
    reste: []                          # [arg]  une chose a faire par puce
    jalon: ""                          # [arg]  prochaine etape, le nom seul

  14:                                  # Questions ouvertes
    ouvert: []                         # [arg]  une question non tranchee par puce
    arbitre: ""                        # [arg]  qui tranche, le role seul

  15:                                  # Lexique et references
    terme: []                          # [arg]  nom canonique = definition courte par puce
    reference: []                      # [arg]  spec/fichier/url source par puce

# SESSIONS SPECIFIQUES AU PROJET — creees une fois, titre FIGE, max 10. Vide si pas besoin.
custom: []
#  - id: c1
#    title: "<titre fige>"
#    lines:
#      - {key: <nom>, rule: arg, list: free}
#      - {key: <nom>, rule: text, max: 160}
"""

REPORT_TPL = """# RAPPORT DE WORKER — le modele commun a TOUS les rapports.
# Un worker ne parle jamais directement a l'humain. Quand il a fini SON todo, il envoie UN
# rapport a l'orchestrateur via send_message(channel='orchestrator', text=...), sur CE format.
# Le worker ne poste rien a l'humain et ne touche jamais au big todo — c'est l'orchestrateur qui cloture.
#
# FORME d'un rapport :
#   title: "Etat du depot"            # titre court : ce que l'orchestrateur voit d'abord
#   tags: [git, mesure]               # recherche par tag
#   desc: "branche HEAD, 3 fichiers"  # une phrase reelle, reprise telle quelle dans la notif
#   verdict: done                     # done | blocked | partial
#   sections: {}                      # optionnel : detail si le rapport en a besoin
#
# REGLES :
#   - le titre dit ce qui est CONSTATATE, jamais ce qu'on espere ; pas de recit
#   - desc = une phrase reelle, reprise telle quelle
#   - verdict honnete : blocked si le worker n'a pas pu faire, partial si incomplet
"""

agentdb.template_put("project", PROJECT_TPL)
agentdb.template_put("skill", SKILL_TPL)
agentdb.template_put("todo", TODO_TPL)
agentdb.template_put("tools", TOOLS_TPL)
agentdb.template_put("spec", SPEC_TPL)
agentdb.template_put("report", REPORT_TPL)

for t in agentdb.templates_all():
    print("==", t["kind"], "==", len(t["body"]), "chars")
