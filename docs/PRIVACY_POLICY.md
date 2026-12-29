# Privacy policy

Hertzon has no telemetry, no advertising and no user accounts. Your projects and results stay on your computer
unless you send them somewhere yourself. This page lists every case in which Hertzon connects to other computers.

As of 27 December 2026.

## Without a request from you

**Update check.** When it starts, Hertzon asks GitHub for the list of releases. As with every web request, GitHub sees
your IP address; the request also carries the text "Hertzon update check". Nothing about you, your computer or your
projects is sent. Switch it off in **Tools > Options > General** or with the environment variable
`HERTZON_NO_UPDATE_CHECK=1`. An update is downloaded only after you click Install.

## Only when you ask for it

**Installation and updates.** The setup downloads Python and the packages Hertzon needs from GitHub and PyPI (the Python
Package Index), and the optional solver SPARTA if you choose it. These servers see your IP address. The offline packages
hold all of this and download nothing.

**Benchmark results.** A Hertzon Bench result is sent to the public site
[hertzon-bench.pages.dev](https://hertzon-bench.pages.dev) only when you submit it, and the dialog shows the data before
that. It holds the times, passes, mesh sizes, memory use and scores of the tests, a description of the computer
(processor, memory, graphics card, device model, operating system, power settings), the versions of Hertzon and its
libraries, and a display name and comment if you enter them. File paths, your user name, the computer's name and your
projects are not sent. The result is public. You get a key with which you can remove it; it is then
no longer shown. To limit the number of
submissions, the site keeps a hash of your IP address and the day; hashes older than a day are deleted with the next
submission.

**Remote and cloud solving.** The project you solve goes to the computer or the cloud provider (Hetzner, AWS, Google
Cloud or Azure) that you set up, under your own account there. Tokens and keys are kept in the key store of your
operating system, or in Hertzon's settings on your computer when there is none.

**AI assistants.** The AI chat is off until you switch it on, and other AI programs reach Hertzon only when you connect
them. They receive what you write to them and what they read from your project, results included. The privacy policy of
the provider you chose applies.
**Local AI** runs the model on your computer: what you write stays there. Only the setup uses the internet; it downloads
Ollama from GitHub and the model from ollama.com (Mistral 5 Nano from huggingface.co), which see your IP address.

**Links.** Links in Hertzon open in your web browser.

## Websites

This website is hosted on GitHub Pages, the benchmark site on Cloudflare. Neither uses cookies or analytics of ours. The
benchmark site asks GitHub for the list of releases from your browser. The hosts process your IP address to deliver the pages; see the
[GitHub privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement) and
the [Cloudflare privacy policy](https://www.cloudflare.com/privacypolicy/).

## Questions

Hertzon is an open-source project by Dominik Mair. For questions, open an
[issue on GitHub](https://github.com/c8501024/Hertzon/issues); issues are public, so leave out personal data.
