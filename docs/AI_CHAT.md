# Built-in AI chat

Hertzon has an AI chat inside its window. Describe the antenna, filter or board you need, and the assistant builds, solves and
tunes it in front of you: the model grows in the 3D view, the solver runs, and every step can be undone with Ctrl+Z.

[![The AI chat of Hertzon has designed a patch antenna and shows its 3D gain](screenshots/ai_chat.png)](https://c8501024.github.io/Hertzon/docs/ai-chat.html)
<!--VIDEO ai/chat chat.webp-->

- **Your choice of AI.** Claude Code, Codex, Gemini CLI or Antigravity with your own account, or an
  [open model on your own computer](#local-ai-a-model-on-your-own-computer) without any account.
- **Real simulation results.** The assistant works with Hertzon's tools: Design Wizard, 3D FEM, planar MoM, circuits,
  optimizers and reports. The numbers come from the solvers, not from the language model.
- **You stay in control.** Every change appears in the open project. By default the assistant has no shell, writes no files
  and has no web access ([security](MCP.md#security-no-tool-runs-code)).

The chat is **experimental**: check results before you rely on them, as you would with any simulation.

## Set it up

1. [Install Hertzon](https://github.com/c8501024/Hertzon/releases/latest) for Windows, macOS or Linux.
2. Click **AI Chat** on the Desktop page of the ribbon (or **View > AI Chat**). The first click asks once whether you want to
   try it. After that the button shows or hides the chat.
3. Choose the agent at the bottom of the chat:

| Agent | What you need |
|---|---|
| Claude (Claude Code) | a Claude subscription or an API key; **Sign in…** in the chat opens the sign-in |
| Codex | the `codex-acp` program, signed in |
| Gemini CLI | a Gemini API key |
| Antigravity | a Google account |
| **Local AI** | no account: Hertzon downloads an open model and sets it up (16 GB of memory or more) |

4. Type what you want and press Enter.

## What you can ask

- *Design a 2.45 GHz patch antenna on 1.6 mm FR-4 and tune it to 20 dB return loss.*
- *Show me S11 over frequency and the 3D gain.*
- *Make the substrate 0.8 mm thick and compare the bandwidth.*
- *Why does the analysis not converge?*
- *Build a hairpin filter at 5 GHz with 10 % bandwidth, first as a circuit, then check it in 3D.*
- *Is the power board supply.kicad_pcb below the EMC limit? The oscilloscope file is beside it.* ([a whole
  conversation](TUTORIAL.md#22-the-emc-check-with-an-ai-assistant))

The assistant answers in the language you write in. Larger models handle whole designs; small local models suit clear,
single steps.

## How it works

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

The chat starts in the project's folder.

## Local AI: a model on your own computer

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
