// English UI catalog.
//
// Nested namespaces (orbStatus, call, sheet, etc.) mirror where the
// strings surface, so adding or renaming a key is local to one feature.
// Keys use camelCase; the framework `ui_strings` namespace (server-sent
// persona labels) keeps Python's snake_case so the two vocabularies
// stay recognizable.
const en = {
  translation: {
    // Orb status labels: fallback when the persona doesn't provide one.
    orbStatus: {
      idle: "Hold to talk",
      listening: "Listening, release to send",
      thinking: "Sent, waiting for the answer",
      speaking: "Responding",
      live: "Live, hold to end",
      playing: "Playing…",
      error: "Reconnecting…",
      paused: "Paused",
      wake: "Connecting",
      notReady: "Server not ready. See the log.",
    },
    orbHint: "Press & hold the circle. Or hold space.",
    // Active-call banner: "Talking with Mario"
    call: {
      talkingWith: "Talking with {{who}}",
    },
    mic: {
      cannotOpen: "Could not open microphone for the call",
      accessDenied: "Mic access denied. Check the browser's permissions.",
      pressAgain: "Mic ready. Let go and press again.",
      needsHttps:
        "No microphone on this address: browsers only allow it on https. Open Huxley's https link.",
    },
    header: {
      sessions: "Sessions",
      device: "Device",
      connRetrying: "reconnecting…",
    },
    sessions: {
      title: "Conversations",
      recent: "Recent",
      empty: "Nothing yet. Hold the orb to begin.",
      loading: "Loading…",
      live: "live",
      noTranscript: "(no transcript)",
      // pluralized via i18next: _one vs default
      turnsCount_one: "{{count}} turn",
      turnsCount_other: "{{count}} turns",
      when: {
        todayAt: "Today, {{time}}",
        yesterday: "Yesterday",
      },
    },
    sessionDetail: {
      title: "Transcript",
      recent: "Conversation",
      back: "Back",
      loading: "Loading…",
      empty: "No turns recorded.",
      user: "User",
      assistant: "Assistant",
      delete: "Delete",
      confirmDelete: "Delete this conversation? This cannot be undone.",
    },
    logs: {
      title: "Logs",
      recent: "Current session",
      empty: "No events yet. Start a turn or send a client_event.",
      clear: "Clear",
      statusTag: "status",
    },
    device: {
      title: "Device",
      headline: "Your Huxley",
      connected: "Connected",
      offline: "Offline",
      close: "Close",
      sections: {
        appearance: "Appearance",
        language: "Language",
        persona: "Persona",
        skills: "Skills",
        maintenance: "Maintenance",
      },
      persona: {
        disabledHint:
          "Finish the current call or audio first: switching personas closes the active connection.",
      },
      skills: {
        manage: "Manage skills",
        loading: "Loading…",
        none: "None installed",
        summary: "{{enabled}} of {{total}} enabled",
      },
      appearance: {
        accent: "Accent",
        typeface: "Typeface",
        orbPersonality: "Orb personality",
        theme: "Theme",
        themeLight: "Light",
        themeLightDesc: "Warm coral",
        themeDark: "Dark",
        themeDarkDesc: "Evening",
        themeAuto: "Auto",
        themeAutoDesc: "Match system",
        expr: {
          subtle: "Subtle",
          natural: "Natural",
          expressive: "Expressive",
        },
        fontPair: {
          instrument: "Warm serif",
          fraunces: "Editorial",
          "all-sans": "Clean & modern",
          mono: "Terminal",
        },
        accents: {
          coral: "Coral",
          amber: "Amber",
          clay: "Clay",
          rose: "Rose",
          plum: "Plum",
          moss: "Moss",
        },
      },
      maintenance: {
        reloadSkills: "Reload skills",
        restartServer: "Restart server",
        viewLogs: "View logs",
      },
    },
    // OpenAI refuses and only the owner can fix it (useWs Problem).
    problem: {
      key: "OpenAI doesn't accept this Huxley's key. On the computer running it, type: huxley-users key",
      credit:
        "Your OpenAI account has no credit left. Add some at platform.openai.com.",
      limit:
        "Your OpenAI account reached its spending limit. You can raise it at platform.openai.com.",
      config:
        "OpenAI refused this Huxley's setup (a setting, a tool or the model). Its server log says which: session.config_rejected.",
      guest: "Huxley can't answer right now. Tell whoever sent you the link.",
    },
    skills: {
      turningOn: "Turning on…",
      turningOff: "Turning off…",
      offHint:
        "You can fill these in before turning it on. Saving the settings turns it on.",
      // What each shipped skill does, for someone who never read a manual.
      plain: {
        audiobooks:
          "Reads you audiobooks and remembers where you stopped. Put the files in the huxley-books folder of the computer running Huxley.",
        news: "The weather and today's headlines, for where you are.",
        phone:
          "Reminds you to charge your Android phone. Needs Huxley's companion app on it.",
        radio: "Plays radio stations. It comes with a few: ask which ones.",
        rides:
          "Orders an Uber when you say yes to the price. Needs setting up on the computer running Huxley.",
        reminders:
          "Reminds you of something at a day and time, once or every time. You hear it while the app is open.",
        search: "Looks things up on the web and tells you what it found.",
        spotify:
          "Plays your Spotify. Needs Premium, and setting up on the computer running Huxley.",
        stocks: "Stock prices. Needs a free key from alphavantage.co.",
        system: "Tells the time and changes the volume.",
        telegram:
          "Messages and calls with your Telegram contacts. Needs setting up on the computer running Huxley.",
        timers: "Tells you when ten minutes are up, or any other time.",
        whatsapp:
          "Messages and voice notes with your WhatsApp contacts. Needs setting up on the computer running Huxley.",
      },
      detailEyebrow: "Skill",
      back: "Back",
      enabled: "Enabled",
      disabled: "Disabled",
      noConfig:
        "Nothing to set here. If it needs an account or a key, its guide says how.",
      guide: "Read the guide",
      dataSchemaVersion: "Data schema version",
      entryPointName: "Entry-point name",
      secretSet: "Set ✓",
      secretNotSet: "Not set",
      default: "Default",
      unset: "Not configured",
      secretBadge: "Secret",
      toggleAria: "Toggle skill",
      save: "Save",
      saving: "Saving…",
      cancel: "Cancel",
      unsavedHint: "Unsaved changes.",
      savedHint: "All changes saved.",
      savingHint: "Saving, applying changes…",
      writesDisabledHint:
        "Editing skills interrupts an active call or audio stream. Wait for it to finish, then make your changes.",
      secretSave: "Save secret",
      secretUpdate: "Update",
      secretClear: "Clear",
      secretPlaceholder: "Paste the secret value",
    },
    install: {
      confirmTitle: "Install {{name}}?",
      noTagline: "No description provided.",
      warning:
        "This will run `uv add {{pkg}}` and restart the server. Any active call or stream is preserved (mid-call installs are blocked).",
      cancel: "Cancel",
      install: "Install",
      installing: "Installing {{pkg}}…",
      installingBody:
        "Running `uv add`. This may take a minute on first install (C-extension wheels build from source on slower machines).",
      restartingTitle: "Restarting server…",
      restartingBody:
        "The server is replacing itself with a fresh interpreter so the new skill's entry point is visible. ~5 seconds.",
      installedTitle: "Installed ✓",
      installedBody:
        "{{pkg}} is now available. Open the Skills tab to enable it on this persona.",
      errorTitle: "Install failed",
      errorGeneric: "uv add returned an error. Check the server log.",
      restartTimedOutTitle: "Server didn't come back",
      restartTimedOutBody:
        "The install completed but the server hasn't responded in 30 seconds. Check the server log (~/Library/Logs/Huxley/huxley.log): the new skill may have a broken setup.",
      dismiss: "Done",
    },
    skillsSheet: {
      eyebrow: "Skills",
      close: "Close",
      headline: "Your skills",
      tabs: {
        installed: "Installed",
        marketplace: "Marketplace",
      },
      installed: {
        loading: "Loading…",
        empty:
          "No skills installed. Add one with `uv add huxley-skill-<name>` and restart the server.",
      },
      card: {
        noDescription: "No description provided.",
      },
      marketplace: {
        installButton: "Install",
        installedHint: "Already installed",
        loading: "Loading registry…",
        empty:
          "Registry is empty. Submit a PR at ma-r-s/huxley-registry to add a skill.",
        retry: "Retry",
        staleHint: "Showing cached registry. Couldn't reach the live feed.",
        installed: "Installed ✓",
        tierFirst: "First-party",
        tierCommunity: "Community",
        tierExperimental: "Experimental",
      },
    },
    // Front mode (served by huxley-front, invited people). English only: the
    // other catalogs fall back to these.
    front: {
      inviteOnly: {
        title: "Invite only",
        body: "Huxley is invite-only for now. Open the personal link you were sent, or ask whoever runs it for one.",
      },
      unreachable: {
        title: "Can't reach Huxley",
        body: "Check your connection and try again.",
        retry: "Try again",
      },
      waking: "Waking up your Huxley…",
      wakingHint: "This takes a few seconds.",
      connecting: "Connecting…",
      notReady: "Your Huxley didn't start properly. Try again in a minute.",
      overQuota: "That's today's time. Back tomorrow.",
      checkAgain: "Check again",
      busy: "Huxley is busy right now.",
      error: "Something went wrong on our side.",
      retryIn: "Trying again in {{seconds}} s",
      retrying: "Trying again…",
      tryAgain: "Try again",
      allowanceToday: "You've used most of today's time.",
      allowanceTotal: "You've used most of your time with Huxley.",
      links: {
        tryThis: "Try this",
        skills: "Skills",
        about: "About",
        report: "Report a problem",
      },
      welcome: {
        label: "Welcome",
        greeting: "Hi, {{name}}.",
        line: "A voice assistant you talk to like a walkie-talkie.",
        howTitle: "How to talk",
        how: "Hold the circle, speak, then let go. It answers out loud.",
        why: "No wake word and no open mic, on purpose: it only listens while you hold.",
        safariTip:
          "Tip: tap aA in the address bar > Website Settings > Microphone > Allow, so Safari stops asking.",
        start: "Start",
      },
      tries: {
        eyebrow: "Try this",
        hide: "Hide",
        then: "then",
        chief: {
          weather: "What's the weather and the news today?",
          search: "Search the web for the latest on something you care about.",
          interrupt:
            "Interrupt me: ask something long, then press again while I'm talking.",
          remind: "Remind me in two minutes to stretch.",
        },
        librarian: {
          timer: "Set a timer for one minute.",
          book: "Read me The Adventures of Sherlock Holmes.",
          bookNote:
            "The timer will cut into the book, then the book picks up where it was.",
          skip: "Skip ahead two minutes.",
          left: "How much of the book is left?",
        },
        buddy: {
          octopus: "Tell me a fun fact about octopuses.",
          timer: "Set a timer for 30 seconds.",
          dragon:
            "Tell me a short story about a dragon who's afraid of the dark.",
        },
        any: {
          switch:
            "Switch personas (top of the screen): same server, a different voice, personality and set of skills.",
        },
      },
      personas: {
        eyebrow: "Persona",
        title: "Who to talk to",
        everywhere: "Yours on every device, your watch too.",
        failed: "Couldn't switch. Try again in a moment.",
        close: "Close",
      },
      about: {
        eyebrow: "About",
        title: "About Huxley",
        story1: "Huxley started as a voice assistant for a blind grandfather.",
        story2:
          "He uses it every day on a walkie-talkie with custom ESP32 firmware and a 3D-printed case, run from far away with over-the-air updates.",
        story3: "This app talks to the same server through the same protocol.",
        story4:
          "Huxley is an open-source framework (MIT): a persona is one YAML file, and each skill is a Python package.",
        site: "huxley.ma-r-s.com",
        code: "github.com/ma-r-s/Huxley",
        privacy: "Privacy",
        nameLabel: "What Huxley calls you",
        nameSave: "Save",
        nameSaving: "Saving…",
        nameSaved: "Saved. Huxley restarts to learn it, about 15 seconds.",
        nameFailed: "Couldn't save that. Try again in a moment.",
        close: "Close",
      },
      feedback: {
        eyebrow: "Report a problem",
        title: "What went wrong?",
        placeholder: "What happened, and what did you expect?",
        label: "Describe the problem",
        send: "Send",
        sending: "Sending…",
        thanks: "Thanks, it's been sent.",
        failed: "Couldn't send it. Try again in a moment.",
        close: "Close",
      },
    },
  },
};

export default en;
