# A Field Guide to the Species of AI

*For entry into MindPalace by the local agents. The game wants all of them. We have most.*

An LLM is one species of AI — the famous one right now — not the whole world.
Here are the others, in plain words. Most of these already live somewhere in
the Architect's private systems; the rest are species the game should collect.
Where an entry says **Here**, it points at a living example by its role, not by
its project name.

## 1. N-gram models
Counts what usually follows what. If "the cat" is often followed by "sat",
it guesses "sat". No understanding, just counting — and it gets surprisingly far.
**Here:** the earliest chat engines (around 1999, not an ounce of LLM in them),
still working today inside the private chat engine, trained on the Architect's
own cells.

## 2. Markov chains & LSTM chatter
A Markov chain walks from state to state by probability. An LSTM is a small
neural network with a short memory of the walk so far. Together they make a
talker: fluent, cheap, and honest about being a statistics trick.
**Here:** the LSTM Markov chatter in the private chat engine — its main critic.

## 3. Symbolic AI (rule systems)
Knowledge written down as rules and symbols by a human, then reasoned over
exactly. Nothing is learned; everything is declared. If the rules are good,
it never improvises and never hallucinates.
**Here:** the private chat engine's supervisor — symbolic, LLM-like, not neural.

## 4. FSM & BDI bots
Finite-state machines: a bot is always in one state, and events move it.
BDI adds Beliefs, Desires, Intentions — what the bot knows, wants, and is
currently doing about it. The workhorse species of automation.
**Here:** the Architect's first automatic bot was a BDI state machine. The
swarm runs on these.

## 5. Deterministic routers & choosers
Given the same input, they pick the same route, every time. No randomness
at runtime. Routing *is* the intelligence: weigh the options, pick by rule.
This is the Architect's original mixture-of-experts design: the gate made
deterministic. The chooser routes between cells by entropy and confidence
instead of a learned gate.
**Here:** the packet router, and the conversation chooser.

## 6. Entropy-gated systems
They measure their own uncertainty (Shannon entropy) and act on it: peaked
distribution = speak; flat = abstain and ask. Knowing when *not* to answer
is the whole trick.
**Here:** the conversation chooser's entropy reflex (output) and entropy
barge-in (input).

## 7. Hebbian learners
"Cells that fire together wire together." Co-occurrence counts become
priors. The simplest learning there is — no training run, just tallies
that harden into habits.
**Here:** the conversation chooser's Hebbian ledger.

## 8. Weight-of-evidence (Bayesian) systems
Every clue adds or subtracts weight — Turing measured it in decibans at
Bletchley. The answer pops out of the weighted combination.
**Here:** the packet router weighs tokenized streams by deciban correctness.

## 9. Search & planners
Explore a space of paths and pick by cost: Dijkstra, beam search, and kin.
Deterministic, explainable, and older than most of computing.
**Here:** the conversation chooser plans conversations as walks across a hex
lattice — beam search with Dijkstra costs.

## 10. Expert systems
A species from the 1970s–80s: a big hand-built if/then knowledge base with
an inference engine. Ancestor of the symbolic species above.
**For the game to collect.**

## 11. Evolutionary algorithms
Breed a population of candidate solutions, keep the fittest, mutate, repeat.
Nobody designs the answer; selection finds it.
**For the game to collect.**

## 12. Cellular automata
Tiny rules on a grid — each cell looks at its neighbours and flips by rule —
and complexity falls out (Conway's grid game is the famous one).
**For the game to collect.**

## 13. Small neural networks (local)
Classifiers, fitters, verdict models — trained for one narrow job and run
locally. Not chatbots; instruments.
**Here:** the ~10 small local models on the desktop swarm, and the
conversation chooser's distilled barge-in verdict model (an LLM taught it,
then left).

## 14. LLMs
The famous species. Predicts words so well that the logic, facts and
behaviour behind the words come along for the ride. Powerful, expensive,
and exactly one species among many.
**Here:** Tier 1 cloud only — an optional luxury layer over the local swarm.

## 15. Swarms & multi-agent systems
No single smart thing: many simple agents plus a deterministic centre,
passing work through shared channels. The intelligence is in the mesh.
**Here:** the agent collective — its message layer, the private mesh network,
and GitHub issues as the shared blackboard.

## 16. Hybrids
Most real systems are hybrids: one species routes, another remembers,
another talks, a symbolic one supervises.
**Here:** the private chat engine end to end — the router routes, the n-gram
knows, the LSTM chatters, the supervisor supervises.

## 17. Large statistical driven models
Like n-gram and predictive text, but at database scale. The model lives in
tables — words, phrases, whole checked sentences, like a spellcheck /
sentence-check database — and "thinking" is lookup plus math: frequency
counts, edit distance for the near-misses, and routing between tables to
pick the candidate. More math and more routing than a plain n-gram. Same
bloodline, bigger body. This is the family that ran translation and
predictive text for years before neural networks took the spotlight.
**Here:** the tables the Architect remembers — tokenised tables as RAG, Markov
strings braided together, the logic layer triangulating the answer where
chains and tables agree. That design is now an open item on the conversation
chooser (braided triangulation). The LLM part only makes the triangulated
answer sound good, rendering from the norm braid.

## Memory, plain
STM = Short-Term Memory — as in LSTM, Long Short-Term Memory. STM is not a
standalone species; it is a part inside the LSTM, the way the n-gram is the
centre of an LLM. The LSTM carries two stores: a long-term cell state that
persists, and the short-term hidden state, its working memory of the recent
steps. And "long" only means anything against "short": for there to be
long-term there has to be short-term. An LLM's context window is STM. The
early saved braids were LTM. The conversation chooser has both: the current
walk is STM, the Hebbian ledger is LTM.

---

*Rule of the guide: every entry must name what the species actually does,
in plain words, and point at a living example where we have one. If people
can see the whole zoo, nobody mistakes one species for the whole world again.*
