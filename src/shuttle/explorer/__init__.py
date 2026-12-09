"""The visual explorer (`shuttle ui`): a local, read-only web page over a memory store.

`views` shapes what `shuttle.graph.explore` reads; `server` serves it with the one static
page `index.html`, which has no build step and loads nothing from the network.
"""
