# shuttle

A graph query tool for agents, built on [Relate](https://relatedb.ai). An agent asks a
plain-language question of a Relate graph and gets an answer, or a clear refusal, in one call.
Each judgment made along the way is stored in the graph and reused.

Work in progress for the Relate by Neo4j Hackathon. Setup, run modes (live with your own API
keys, or replay with none) and measured results will be documented here as they land.

Python is managed with [uv](https://docs.astral.sh/uv/) only.
