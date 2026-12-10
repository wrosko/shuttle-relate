"""The live session behind `shuttle try`: a real agent using shuttle's tools, shown step by step.

    model     the contracts: a tool `Step`, one `Exchange` (a question and what the agent did),
              a `TourStep`
    prompts   what the agent is told
    toolbox   shuttle's MCP tools, called in this process, with every Relate statement traced
    loop      the agent loop: model turn, tool calls, a reminder to teach the memory
    narrate   a step in plain words (pure)
    tours     the suggested steps for the data sets shipped with the repository
    shell     the interactive session: questions, /why, /relate, /memory, /change, /correct

The agent is the part an MCP client's own model plays. Everything it learns goes through the
same tools `shuttle mcp` serves, into the same memory file.
"""
