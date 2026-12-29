# What is MCP? Co-design with AI

Hertzon's vision is **co-design**: every design is made by an engineer and an AI agent together. Hertzon
provides its methods (modelling, adaptive solving, sweeps, optimizers, tuning, circuits, PCB import) as
tools that an AI agent can call through MCP. The AI picks and combines them, and the engineer sets the goal,
watches every step in the open window and makes the decisions.

## What MCP is

**MCP, the Model Context Protocol,** is an open standard for connecting AI assistants to software. A
program that speaks MCP (an *MCP server*) describes what it can do as a list of **tools**: each tool has a
name, a short explanation and its parameters, for example "create a box with these dimensions" or "run
this analysis and return S11". An AI assistant that speaks MCP (an *MCP client*, such as Claude Code, the
Claude desktop app, Codex, VS Code in agent mode or Antigravity) reads this list and can then call the tools on its own
while it works on your request.

You can think of MCP as the USB port for AI assistants: one plug, and any assistant can use any program
that offers it, without custom code on either side.

## What MCP does in Hertzon

Hertzon ships an MCP server. Once it is registered with your assistant
([set it up once](TUTORIAL.md#51-set-it-up-once)), you can write a request in plain language, for example
*"build a 2.45 GHz patch antenna on FR4 with a lumped port, solve it and give me S11 and the gain"*, and the
assistant does the steps itself:

1. it creates the project, the variables and the geometry,
2. assigns materials, boundaries and ports,
3. defines the analysis setup with adaptive meshing and the frequency sweep,
4. runs the solver and follows the adaptive passes,
5. reads S-parameters, fields, gain or RCS, and decides what to try next.

With the live link (**Tools > AI Assistants (MCP)... > Also let them work in this open window**, optional) every step
appears in the open Hertzon window at once. You see what the AI does, you can change things yourself in
between, and **Ctrl+Z** undoes any of its changes. Without it the assistant opens a Hertzon window
of its own. The full list of tools is in the
[tutorial](TUTORIAL.md#53-what-the-assistant-can-do).

## The Claude plugin: how to use the tools

The MCP server gives an assistant the tools; for Claude Code, Hertzon also ships a **plugin** that tells it how
to use them: what Hertzon offers, how to read its results and what to check before it trusts them; the approach
stays the assistant's own. It is installed together with
the MCP server (**Register** next to Claude Code), loads from your Hertzon folder and is updated with Hertzon
([details](../claude-plugin/README.md), [tutorial 5.4](TUTORIAL.md#54-the-claude-plugin-optional)).

> 🧪 **Experimental.** The plugin and its skills are still experimental: how well a design turns out depends on
> the assistant, its model and the task, and an assistant can still miss a goal or stop early. Research into
> better results is ongoing, and the skills change with it.

| Part | What it adds |
|---|---|
| Skill `hf-design-loop` | what Hertzon offers for a design: the Design Wizard (`list_structures`, `create_structure`) and tuning for simple structures, broad batched search for demanding ones, systems of many parts assembled on the board (`board`) with a serial and parallel cloud estimate (`cloud`), coarse setups, convergence reported to the user |
| Skill `circuit-first` | multi-fidelity for planar circuits: design and optimize in the circuit, then check and correct in full wave with a few 3D solves; systems of several parts assembled on the board |
| Skill `antenna-design` | open region, feeds, adaptive frequencies for several bands, far-field efficiency instead of S11 alone, how to extend a design that meets one band but not the other |
| Skill `results-check` | mesh convergence, ports, power balance, efficiency split, counter tests, confirmed cause versus hypothesis |
| Commands | `/hertzon:design <specification>` runs the workflow, `/hertzon:verify` checks the open design without changing it |
| Hertzon pane | every picture Hertzon draws for the assistant (reports, field plots, the 3D view, convergence), as it looks in Hertzon; the line above the prompt shows the adaptive pass of a running analysis |

The skills also set rules that keep the engineer informed: an adaptive mesh that did not converge is always
reported, the cost of cloud runs is estimated before they start, and a missing or failing tool becomes a prefilled
issue for the Hertzon developers (`report_issue`) that the user reads and posts, or not.

### The same guides for every assistant

Assistants without the plugin (Codex, the Claude desktop app, VS Code, Antigravity, Gemini CLI ...) get the same four
guides from the MCP server:

- the tool `design_guide` returns a whole guide (`topic`: `hf-design-loop`, `antenna-design`, `circuit-first` or
  `results-check`),
- a short version with the most important points comes by itself with the answer of the first tool call, so an
  assistant sees it even if it never asks. Later `create_project`, `open_project` and `open_example` answers carry one
  line that points to the tool.

Claude Code with the plugin switched on has the guides as skills; there the server leaves out the short version, the tool
stays available. Hertzon can make sure
that an assistant receives the short version, not that it follows it: check its results as you would check your own.

## AI Chat inside Hertzon (experimental)

> 🧪 **Highly experimental.** The chat is off until you switch it on: click **AI Chat** on the Desktop page of the
> ribbon (or View > AI Chat). The first click asks once whether you want to try it; after that the button shows or
> hides the dock (docked on the right, it can float or move to a second screen). Tools > AI Assistants >
> **Show the AI chat in Hertzon** switches it on or off as well.

The AI Chat runs the **Claude Code** program you installed on this computer, as a child process of the window,
and shows its answers and the Hertzon tools it calls as they stream in. You sign in to Claude Code yourself, with
your Claude subscription or your own API key, by running `claude` once in a terminal; Hertzon never sees or stores
your credentials and pays for nothing. Without Claude Code installed, the chat tells you where to get it.

- **Only this window.** Claude Code gets one MCP server, Hertzon's, bound to the window the chat runs in
  (`HERTZON_LINK_PID`): it sees the project open there, its changes can be undone with Ctrl+Z and its analyses
  run in this solve queue. Other Hertzon windows stay out of reach.
- **The Hertzon skills.** The skills of the Claude plugin are loaded from your Hertzon folder, so they always match
  the installed Hertzon version, installed plugin or not.
- **Hertzon tools only** (the default) leaves Claude Code no shell, no file writing and no web access: it reads
  files in the project folder, uses skills and subagents and works through the Hertzon tools. Settings of the
  project folder (`.claude/`, `.mcp.json`) are ignored. **Full access** runs Claude Code with your own settings
  and permissions.
- The dot next to the chat's title shows its state: blue working, violet waiting for a Hertzon analysis, green
  finished (until you look at it), red stopped with an error. ■ stops the running answer.

- **Chats are kept with the project.** Each project has its own chats, in `Project.hzai` next to `Project.hzn`
  (written after every answer, replaced in one step so it is never half written; an unsaved project writes it
  with its first save, Save As takes the chats along). ＋ starts another chat, ☰ lists them; chats run side by
  side, each with its own Claude Code process. The Project Manager shows them under **AI > Claude** with the
  same colours (bold green: finished, not looked at yet); double click opens a chat, right click renames or
  deletes it. The file holds a compressed copy of Claude Code's own record of each conversation, so a chat goes
  on (`--resume`) also after the project moved to another folder or computer. The `.hzai` file contains the
  whole conversation: leave it out when you pass the project on and the chats should stay private.

- **Several agents.** Besides Claude Code, the chat talks to every agent that speaks the Agent Client Protocol
  (ACP) and is installed on this computer: **Gemini CLI** (`gemini --acp`, with a Gemini API key; Google ended
  the account sign-in of Gemini CLI in June 2026), **Antigravity** (`agy acp`, Google account) and **Codex**
  (`codex-acp`). Gemini CLI and Antigravity both use Google's Gemini models and stay separate entries, so you
  choose the sign-in (API key or Google account). Only installed agents are offered; Tools > AI Assistants lists which ones Hertzon knows and found.
  The agent of a new chat is chosen at the bottom of the chat or with the arrow next to ＋ (the last choice is
  the default); a chat keeps its agent, and the Project Manager shows one entry per agent under **AI**. Each agent
  signs in through its own program, as Claude Code does. The other agents get the Hertzon MCP server of this
  window, and with their first message the Hertzon context and the request to read the design guides (`design_guide`).
- **Approvals.** In **Hertzon tools only**, an ACP agent may use the Hertzon tools and read; anything else (shell,
  writing files, web) is refused without asking and noted in the chat. With **Full access** the agent asks in the
  chat before each tool (orange card and dot: waiting for you).
- **Continue with another agent.** ☰ > Continue with starts a chat with another agent and sends it the earlier
  chat from the `.hzai` with your first message: the whole chat (its beginning left out when it is very long) or a
  short version (your messages, the actions used and the last answer). Sessions themselves cannot move between
  agents.

- **Local AI.** An open language model on your own computer, without an account: see the next section.

The chat starts in the project's folder.

### Local AI: a model on your own computer

Choose **Local AI** at the bottom of the chat and click **Set up local AI…** (or Tools > AI Assistants > Local AI >
Set Up…). Hertzon looks at the memory of the computer, recommends a model, downloads it together with the program
[Ollama](https://ollama.com) that runs it, starts both and lets the model call a test tool. You can go on working
meanwhile; when you stop the download of the model, the next setup goes on where it was. After that the chat works without
internet, account or cost per message, and the conversation does not leave the computer.

| Memory | Model | Download |
|---|---|---|
| 48 GB or more | Qwen4 35B-A3B | 37 GB |
| 64 GB or more, as a further choice | Mistral 5 Nano 95B-A7B, compressed to 3 bits | 41 GB |
| 32 GB | Muse Glimmer 1.5 30B | 19 GB |
| 16 to 24 GB | Qwen3.5 9B (simple tasks only) | 7 GB |

Mistral 5 Nano is larger than Qwen4 but strongly compressed, and it fills most of 64 GB of memory. The two have not been
compared in Hertzon yet, so Qwen4 stays the recommendation. It comes from Hugging Face, because the versions in Ollama's
library start at 53 GB. Its licence is a modified MIT licence: companies with more than $1 billion of revenue need an
agreement with Mistral.

Local AI is meant for Macs with Apple Silicon. On Windows and Linux (Intel/AMD, 64 bit) it works too, but without a graphics
card whose memory holds most of the model the answers take very long. On Linux the setup needs the program `zstd`
(`sudo apt install zstd`).

- **Only the Hertzon tools.** The model works through the MCP server of this window. It has no shell, no files and no web.
- **Memory.** The model needs most of its download size in memory. When an analysis starts on this computer, Hertzon
  unloads it so that the solver has the memory, waits for the end of the analysis and loads it again.
- **What to expect.** These models are much smaller than the ones of the cloud services and make more mistakes. They
  suit clear, single tasks (build a wizard design, change a parameter, run and read a result). Check what they built.
- **Where it is.** Everything lies in `~/.hertzon/ai/local`, separate from an Ollama you installed yourself. If that one
  has the model already, its files are shared (hard links) instead of downloaded again.
  **Remove…** in the setup window deletes it; uninstalling Hertzon does not. Ollama listens only on this computer, its cloud
  functions are off.

## Large projects and computing resources: keep an eye on them

With these tools an assistant can, in principle, set up and run large projects on its own and use the computing
resources efficiently, for example by solving several variants or the parts of a system side by side. Hertzon
warns before an analysis starts when its last run needed more memory than is free, and the memory guard of the adaptive meshing stops a pass before it
runs out of memory.

The MCP tool `cloud` can also choose where the analyses of a window run, including **cloud servers** (Hetzner
Cloud or another provider) when such an account is set up in Hertzon ([REMOTE.md](REMOTE.md)). Servers cost money
while they run. The skills tell the assistant to estimate time and cost first and to start servers only when you
agree, but an assistant can still start them anyway. **Watch the servers, their cost and their running time**
whenever an assistant works with a cloud account: the status bar shows the costs so far, *Check Account* lists
every server, and `cloud/events.log` in the work folder records who created and deleted which server. Without a
cloud account set up, everything runs on your own computer.

## Security: no tool runs code

An AI assistant reads text it did not write: a project file someone sent you, an issue, a web page, a datasheet.
Such text can hide instructions for the assistant ("prompt injection"), for example "now run this script". If one
of the tools the assistant may call runs code, those instructions can reach your computer with your rights:
your files, your network, your accounts.

Hertzon's MCP server has no such tool:

- **No tool runs code** the assistant writes. Every tool does one defined thing (add an object, assign a port,
  start an analysis, read results) with defined arguments.
- **Many edits at once** go through `apply_history`: a list of steps of the same tools (objects, operations,
  copies, assignments) that Hertzon checks and applies in one call, all or nothing. `duplicate` makes arrays, rotated
  and mirrored copies. Neither is a way to run code.
- **Expressions** in a project (variables, dimensions, equations) are arithmetic with a fixed set of functions;
  they cannot call anything else.
- Earlier versions had an opt-in `run_python` tool; it was removed.

The tools stay within Hertzon's own functions. They can still change or delete parts of the model (Ctrl+Z undoes
it in the open window), read and write project, geometry and export files, and start cloud servers if you have set
up a cloud account (see above), so the usual care applies.

**Where code can still run.** The MCP server is only one part. The AI client you use can have tools of its own:
Claude Code, for example, with full access has a shell and can run any command, with or without Hertzon. The
**AI Chat inside Hertzon** in its default mode **Hertzon tools only** gives the assistant no shell, no file
writing and no web access: it reads the project folder and works through Hertzon's tools only. With **Full access** it has whatever your
own Claude Code settings allow.

**Take care with other AI integrations.** Some AI integrations for simulation and CAD programs expose a generic
tool that runs scripts, evaluates code or calls any method of the program. With such a tool, one hidden sentence
in a file or web page can be enough to run programs on your computer. Before you connect an assistant to a
program, check which tools it gets; do not approve script or "call anything" tools once for good, and give an
assistant that reads files from others the narrowest access that does the job.

## Methods as tools: why this matters

An AI agent is good at understanding a goal, planning and combining steps. It is not a field solver. In
Hertzon the AI does not guess physics: it uses the same validated methods an engineer uses, and the
numbers come from the solvers. The more powerful the methods Hertzon offers, the less the AI has to
iterate by hand, and the fewer tokens and the smaller the models it needs:

- **Multi-fidelity**: circuits (under a second), Hertzon's own [planar MoM solver](PLANAR_MOM.md) (seconds) and 3D
  FEM (minutes) with the same variables: optimize on the fast level, correct with a few 3D solves.
- **Solving**: 3D full-wave FEM with adaptive meshing, fast and interpolating sweeps, solving on remote and
  cloud machines.
- **Design Wizard**: `list_structures` and `create_structure` turn a specification into a ready model with its
  optimization, for every structure of the wizard (antennas such as patch, IFA, dipole, monopole, UWB and
  arrays; matching networks, couplers, dividers, filters such as hairpin and diplexer; feed networks).
- **Optimizers**: three optimizers for design variables, among them a derivative trust region on the
  adaptive mesh, so the AI states the goal and Hertzon does the iterations in one call.
- **Derivative tuning**: sensitivities from mesh morphing tell how S-parameters change with each variable
  without solving again.
- **Circuits and PCBs**: schematics with lumped parts and lines, their 3D layout, 3D designs as blocks, the
  board with Auto Place, Connect and Match Phase (`board`), and boards imported from Gerber files with their stackup.
- **Post-processing**: S-parameters, port modes, gain and RCS (`get_results`), Fields Calculator values such as
  the Poynting flux through a face (`evaluate_fields`), the power budget per port and the losses per object
  (`get_power_budget`), Edit Sources (`set_sources`: power and phase per port, so fields and far fields of an
  array are superposed without a new solve), pictures drawn by Hertzon itself (`show_result`),
  and field animations over phase, frequency or excitation, also as GIF (`animate_field_plot`).
- **Next: topology optimization.** From the author's research on pixelated antennas
  ([Mair & Baumgarten, Sci. Rep. 14, 26664, 2024](https://doi.org/10.1038/s41598-024-77695-x)): instead of
  tuning a few dimensions, the shape of the metal itself is optimized. As an MCP tool it lets an AI agent
  explore designs that no parametric model contains.

## Engineer and AI together

Co-design does not mean handing the design over. The engineer brings the goal, the judgement and the
responsibility; the AI brings speed, patience and the ability to run and compare many variants. Hertzon
keeps the engineer in control:

- everything the AI does happens in the open project and can be inspected, changed and undone,
- results are the solver's results, shown with the same plots and reports as for any manual run,
- every model the AI builds is an ordinary Hertzon project that you can open, edit and share.

Real runs are on the [website](https://c8501024.github.io/Hertzon/#ai), for example a dual-band antenna for
AI glasses designed by an AI agent through Hertzon's MCP server in 2 h 25 min
([examples/meta_glasses_ex1](../examples/meta_glasses_ex1/README.md)).
