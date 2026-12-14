# Device skills

Claude Code skills for every project on this machine, unlike `.claude/skills/`,
which only loads inside this repo. Each is linked into the user's skill folder:

```bash
ln -s "$PWD/device-skills/<name>" ~/.claude/skills/<name>
```
