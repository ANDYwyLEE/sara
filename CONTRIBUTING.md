# Taking part in Sara

Sara is developed by its author, Andy, together with an AI agent (Claude, in Claude Code sessions he supervises:
[Built with Claude](README.md#built-with-claude)). You are welcome to take part, and the most useful help needs no
code.

## Tell us what Sara does on your cameras and machines

Sara has run on the machines the [changelog](CHANGELOG.md) names and with the cameras of the author's network.
Other camera brands, GPUs and systems are covered only as far as the tests and the makers' documents reach. A report
of what worked is as welcome as a report of what did not:

- the camera: brand, model, and the form you used (`onvif://`, `hik://`, `dahua://`, `xmeye://`, `reolink://`,
  `axis://`, `tapo://`, `unv://`, or a plain `rtsp://` path);
- the machine: system, GPU, the `--accel` and the encoder you used;
- what `sara doctor` says, and the log lines around a fault (`-l DEBUG`).

What works goes into [Discussions](https://github.com/ANDYwyLEE/sara/discussions) (Show and tell). What does not
has two forms under [Issues](https://github.com/ANDYwyLEE/sara/issues/new/choose): *Camera does not connect*
and *Bug report*.

## Ask and propose

Questions and ideas: [Discussions](https://github.com/ANDYwyLEE/sara/discussions). A change you want: the *Feature
request* form. Sara serves AI agents as well as people ([docs/agents.md](docs/agents.md)): what your agent could
not find out or do through `sara api` or `sara mcp` is worth an issue too.

## Change the code

1. Fork, and make a branch for one change.
2. `pip install -e . && pip install -r requirements-dev.txt`, then `pytest`. The tests need no camera and no GPU
   ([Development notes](README.md#development-notes) say how a test clip stands in for a camera).
3. `git config core.hooksPath .githooks` turns on the guard that refuses a commit with credentials in it.
4. Open a pull request. Its template asks what you changed, why, and on which camera, system and GPU you tried it.
   A change of behaviour comes with its page in `docs/` and a line in `CHANGELOG.md`.

You may write with an AI tool, as this project does. Whoever sends a change answers for it: say how it was tried,
on what.

## Never in an issue, a discussion or a pull request

Passwords, stream keys, tokens, your `cameras.ini`, camera addresses and host names, pictures or clips of people.
Sara's own log lines hide passwords; addresses and names are yours to cut.

## Who answers

New issues and discussions are read as they arrive by the AI agent that works on Sara. It answers under the
author's account and signs each comment as the agent. The author decides what Sara is for and what goes in.

## Licence

Sara is under the [Apache License 2.0](LICENSE). What you contribute is taken under the same licence (its
section 5).
