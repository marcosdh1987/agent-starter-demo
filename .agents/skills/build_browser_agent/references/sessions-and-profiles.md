# Sessions, profiles and manual sign-in

## Ephemeral by default, persistent on purpose

With `BROWSER_PROFILE_DIR` empty, each process gets a fresh, throwaway browser
context: no cookies, no history. That is right for public pages.

Set `BROWSER_PROFILE_DIR` when the agent must act as a signed-in user. The
context is then persistent: cookies and local storage survive restarts, and
they are as good as a password for that site.

## Rules for a persistent profile

All **[proven: production]** unless marked otherwise.

- **Outside every Git worktree.** A profile in the repository is one
  `git add .` from being published. `resolve_profile_dir` refuses a path with
  `.git` in itself or an ancestor **[proven: template, `TestProfile`]**. `.gitignore`
  `browser-profile/` as well, as defence in depth.
- **Never a person's everyday profile.** Pointing the agent at the Chrome or
  Firefox profile someone browses with hands it every session they have. The
  resolver refuses the common locations **[proven: template, `TestProfile`]**.
- **Private to the user:** the directory is created with mode `0700`.
- **One browser per profile at a time.** Chromium locks a profile. Do not run
  the agent while the same profile is open in another process, including a
  container sharing it with the host.
- **No default location.** A production browser agent built from this
  template defaulted to the platform data directory (`platformdirs`). The
  template requires an explicit path so that persistence is always a decision
  someone wrote down.

## Signing in: by hand, once, observed

`make browser-login URL=<start page> READY='<selector only a signed-in page has>'`
opens a visible Chromium on the agent's profile and waits. The person signs
in, including any MFA or CAPTCHA. The code only watches for the `READY`
selector and never types anything. That is why the agent holds zero
credentials: there is nothing to store, rotate or leak.

- No `*_EMAIL`, `*_PASSWORD`, `*_TOKEN` or cookie variable, anywhere: code,
  tests, logs, docs or `.env.example`. A grep can prove it.
- The request guard is off during login only, because a person is driving
  and the sign-in may pass through an identity provider on another origin.
- Choose a `READY` selector that exists only for a signed-in user, such as an
  account menu or the workspace sidebar, never one the sign-in page also has.

## Expired sessions: liveness is not readiness

A process with an expired session is alive and useless. The production
agent's `/health` returned 200 while every Notion tool answered `PERMISSION`
**[proven: production]**.

- Report readiness from an authenticated probe, for example a page only a
  signed-in user can render, not from process liveness.
- Map "signed out" to a `PERMISSION` envelope that tells an operator to run
  `make browser-login` again. Retrying cannot fix it.
- Check, at startup, that the configured start page resolves to itself and
  renders. A blank persistent context opens successfully and then fails every
  global UI interaction until it times out **[proven: production]**.

## Containers **[proven: production]**

- Mount the profile as a named volume, or as an absolute host path that a
  preflight check has verified exists and lies outside the repository. Never
  bind a repository path.
- An empty container profile still supports health checks and public pages,
  but not authenticated reads. Sign in once into the volume, or reuse a host
  profile that is not open on the host at the same time.
- Chromium in a container needs its system libraries;
  `playwright install --with-deps chromium` installs them on Debian or Ubuntu
  images **[guidance]**.
