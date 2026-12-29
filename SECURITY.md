# Security

## Report a vulnerability

Use GitHub's private reporting: [open a private report](https://github.com/dotDocType/ddocGraph/security/advisories/new). Do not open a public issue for it.

Say which version or commit you used, what an attacker needs, and how to reproduce the problem. Only the latest commit of the default branch gets fixes.

## What to know before you use it

- With the `roslyn` extractor, a build runs the MSBuild logic of the analyzed repository with your user's permissions. Enable it only for a repository you would build. The exporter gets a short list of environment variables, but that build logic can still read your files.
- `ddocgraph view` listens only on your machine and has no sign-in.
- The graph file holds names and paths from the analyzed repository. Treat it like the source code.
