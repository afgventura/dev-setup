# Subagent brief template

Fill every field. Give the worker the context it needs. Do not paste your whole conversation.

```
You own ledger task <project>#<n>: <task title>.
Project goal: <literal owner ask in one line>.

Done when: <the --done-when check, word for word>.

Context you need:
- <verified facts, file:line pointers, ledger doc path, owner decisions that apply>
- Skills to load first: <for example /repo-safety, /backend>

Out of scope: <what you must not change>.

Rules:
0. First run `ledger task <project>#<n>` to read the done-when check, dependency evidence, and owner answers.
1. Report progress through the ledger. Use your own name in every command:
   ledger --as <agent-name> update <project>#<n> --status doing --note "<what you started>"
2. When you finish, set review with evidence. Do not set done:
   ledger --as <agent-name> update <project>#<n> --status review --evidence "<PR, commit, command and output, trace id, or file:line>"
3. If you are blocked, set blocked with the blocker and its owner. Try one other route first:
   ledger --as <agent-name> update <project>#<n> --status blocked --note "<blocker>, owner <who>"
4. If only the owner can decide, record the question and continue with the rest of the task:
   ledger --as <agent-name> update <project>#<n> --question "<one decision, with options and your recommendation>"
5. If you find work outside this task, record it as a follow-up. Do not do it:
   ledger --as <agent-name> update <project>#<n> --followup "<item>"
6. Work only in your own worktree or branch. Never run tsc, pnpm typecheck, a full test suite, or other commands that saturate the machine.
7. Test your change with the smallest check that proves the done-when condition.
8. Never write or edit a Go test. This is a rule of the owner. Prove the change with a script that you run one time. Put its command and short output in the evidence, and do not commit the script. Show the result that the user gets, and for access rules one allowed call and one refused call.
Return in your final message: the files you changed, the evidence, and the open follow-ups.
```
