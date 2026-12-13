# Provenance, licences and notices

This is engineering practice, not legal advice. The owner decides what the game is and how close
it stays to its sources.

Keep `docs/legal.md` with the unofficial-project notice, the provenance and licence of every
font, sound and data source, and the policy for trademark mentions and takedown requests.

Themes may parody, pastiche or deconstruct anything the owner likes; the art direction has no
content limits beyond originality and the law.

## Lessons

Each lesson is a rule and its reason. The label says how strong the evidence was: *seen once* (one concrete finding), *seen repeatedly* (recurring failures or independent checks across subsystems), or *owner decision* (an accepted preference, which a new owner may change).

- **11.02** Keep source provenance and licenses for code, fonts, sounds, data references and artwork separately. A code license does not automatically cover every file in a mixed-media repository. *(seen repeatedly)*

- **11.03** Read implementations to understand behavior only within their licensing constraints, and credit permitted reuse. Public availability and a repository license badge do not establish permission for every embedded asset. *(seen repeatedly)*

- **11.04** Keep downloaded rulebooks, source photos and private extraction material outside the public repository. Publish independently expressed facts and rulings rather than the reference documents themselves. *(seen repeatedly)*

- **11.07** Use a clear unofficial-project notice and a deliberate policy for trademark references, monetization and takedown requests. These are project governance choices to confirm, not a universal legal safe harbor. *(seen repeatedly)*

- **11.08** Preserve font source and license files and check naming restrictions when subsetting or outlining. A locally installed attractive font is not evidence that the project can redistribute it. *(seen repeatedly)*

- **11.09** Audit a public push for personal paths, secrets, identities and infrastructure details, then inspect matches in context. Crude secret and hostname patterns produced false positives as well as useful catches. *(seen repeatedly)*

- **11.10** License every public repository explicitly, code and assets separately where they differ, and remove operator-specific information from instructions and examples before publishing. *(owner decision)*
