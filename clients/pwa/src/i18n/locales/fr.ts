// French UI catalog — mirrors `en.ts` one key at a time.
const fr = {
  translation: {
    orbStatus: {
      idle: "Maintiens pour parler",
      listening: "À l'écoute — relâche pour envoyer",
      thinking: "Envoyé — en attente de réponse",
      speaking: "Je réponds",
      live: "En direct — maintiens pour terminer",
      playing: "Lecture en cours…",
      error: "Reconnexion…",
      paused: "En pause",
      wake: "Connexion",
      notReady: "Le serveur n'est pas prêt — voir le log",
    },
    orbHint: "Maintiens le cercle appuyé. Ou maintiens espace.",
    call: {
      talkingWith: "En communication avec {{who}}",
    },
    mic: {
      cannotOpen: "Impossible d'ouvrir le microphone pour l'appel",
      accessDenied: "Micro refusé — vérifie les autorisations du navigateur",
      pressAgain: "Micro prêt — relâche et appuie à nouveau",
      needsHttps:
        "Pas de micro à cette adresse : les navigateurs ne l'autorisent qu'en https. Ouvrez le lien https de Huxley.",
    },
    header: {
      sessions: "Sessions",
      device: "Appareil",
      connRetrying: "reconnexion…",
    },
    sessionDetail: {
      title: "Transcription",
      recent: "Conversation",
      back: "Retour",
      loading: "Chargement…",
      empty: "Aucun tour enregistré.",
      user: "Utilisateur",
      assistant: "Assistant",
      delete: "Supprimer",
      confirmDelete: "Supprimer cette conversation ? Action irréversible.",
    },
    sessions: {
      title: "Conversations",
      recent: "Récentes",
      empty: "Rien pour l'instant — maintiens la sphère pour commencer.",
      loading: "Chargement…",
      live: "en cours",
      noTranscript: "(pas de transcription)",
      turnsCount_one: "{{count}} tour",
      turnsCount_other: "{{count}} tours",
      when: {
        todayAt: "Aujourd'hui, {{time}}",
        yesterday: "Hier",
      },
    },
    logs: {
      title: "Journaux",
      recent: "Session en cours",
      empty: "Aucun événement — démarrez un tour ou envoyez un client_event.",
      clear: "Effacer",
      statusTag: "statut",
    },
    device: {
      title: "Appareil",
      headline: "Ton Huxley",
      connected: "Connecté",
      offline: "Hors ligne",
      close: "Fermer",
      sections: {
        appearance: "Apparence",
        language: "Langue",
        persona: "Persona",
        skills: "Compétences",
        maintenance: "Maintenance",
      },
      persona: {
        disabledHint:
          "Termine d'abord l'appel ou l'audio en cours — changer de persona ferme la connexion active.",
      },
      skills: {
        manage: "Gérer les compétences",
        loading: "Chargement…",
        none: "Aucune installée",
        summary: "{{enabled}} sur {{total}} actives",
      },
      appearance: {
        accent: "Accent",
        typeface: "Typographie",
        orbPersonality: "Personnalité de la sphère",
        theme: "Thème",
        themeLight: "Clair",
        themeLightDesc: "Corail chaleureux",
        themeDark: "Sombre",
        themeDarkDesc: "Soirée",
        themeAuto: "Auto",
        themeAutoDesc: "Selon le système",
        expr: {
          subtle: "Subtile",
          natural: "Naturelle",
          expressive: "Expressive",
        },
        fontPair: {
          instrument: "Serif chaleureuse",
          fraunces: "Éditoriale",
          "all-sans": "Claire et moderne",
          mono: "Terminal",
        },
        accents: {
          coral: "Corail",
          amber: "Ambre",
          clay: "Argile",
          rose: "Rose",
          plum: "Prune",
          moss: "Mousse",
        },
      },
      maintenance: {
        reloadSkills: "Recharger les skills",
        restartServer: "Redémarrer le serveur",
        viewLogs: "Voir les logs",
      },
    },
    // OpenAI refuses and only the owner can fix it (useWs Problem).
    problem: {
      key: "OpenAI refuse la clé de ce Huxley. Sur l'ordinateur où il tourne, tapez : huxley-users key",
      credit:
        "Votre compte OpenAI n'a plus de crédit. Ajoutez-en sur platform.openai.com.",
      limit:
        "Votre compte OpenAI a atteint sa limite de dépenses. Elle se change sur platform.openai.com.",
      config:
        "OpenAI a refusé la configuration de ce Huxley (un réglage, un outil ou le modèle). Le journal du serveur dit lequel : session.config_rejected.",
      guest:
        "Huxley ne peut pas répondre pour l'instant. Prévenez la personne qui vous a envoyé le lien.",
    },
    skills: {
      turningOn: "Activation…",
      turningOff: "Désactivation…",
      offHint:
        "Vous pouvez remplir ceci avant de l'activer. Enregistrer les réglages l'active.",
      // What each shipped skill does, for someone who never read a manual.
      plain: {
        audiobooks:
          "Lit des livres audio et se souvient où vous en étiez. Mettez les fichiers dans le dossier huxley-books de l'ordinateur où tourne Huxley.",
        news: "La météo et les nouvelles du jour, pour là où vous êtes.",
        phone:
          "Vous rappelle de charger votre téléphone Android. Il faut l'application compagnon de Huxley.",
        radio:
          "Joue des stations de radio. Quelques-unes sont déjà là : demandez lesquelles.",
        rides:
          "Commande un Uber quand vous acceptez le prix. À préparer sur l'ordinateur où tourne Huxley.",
        reminders:
          "Vous rappelle quelque chose à un jour et une heure, une fois ou régulièrement. Vous l'entendez quand l'application est ouverte.",
        search: "Cherche sur le web et vous dit ce qu'il a trouvé.",
        spotify:
          "Joue votre Spotify. Il faut Premium, et une installation sur l'ordinateur où tourne Huxley.",
        stocks:
          "Le cours des actions. Il faut une clé gratuite de alphavantage.co.",
        system: "Donne l'heure et change le volume.",
        telegram:
          "Messages et appels avec vos contacts Telegram. À configurer sur l'ordinateur où tourne Huxley.",
        timers:
          "Vous prévient quand dix minutes sont passées, ou toute autre durée.",
        whatsapp:
          "Messages et notes vocales avec vos contacts WhatsApp. À configurer sur l'ordinateur où tourne Huxley.",
      },
      detailEyebrow: "Compétence",
      back: "Retour",
      enabled: "Active",
      disabled: "Inactive",
      noConfig:
        "Rien à régler ici. S'il faut un compte ou une clé, son guide explique comment faire.",
      guide: "Lire le guide",
      dataSchemaVersion: "Version du schéma de données",
      entryPointName: "Nom de l'entry-point",
      secretSet: "Configuré ✓",
      secretNotSet: "Non configuré",
      default: "Par défaut",
      unset: "Non configuré",
      secretBadge: "Secret",
      toggleAria: "Basculer la compétence",
      save: "Enregistrer",
      saving: "Enregistrement…",
      cancel: "Annuler",
      unsavedHint: "Modifications non enregistrées.",
      savedHint: "Toutes les modifications enregistrées.",
      savingHint: "Enregistrement — application des changements…",
      writesDisabledHint:
        "Modifier les compétences interrompt un appel ou un audio en cours. Attends qu'il se termine, puis fais tes changements.",
      secretSave: "Enregistrer le secret",
      secretUpdate: "Mettre à jour",
      secretClear: "Effacer",
      secretPlaceholder: "Colle la valeur du secret",
    },
    install: {
      confirmTitle: "Installer {{name}} ?",
      noTagline: "Aucune description fournie.",
      warning:
        "Ceci exécutera `uv add {{pkg}}` et redémarrera le serveur. Les appels ou audios actifs sont préservés (les installations pendant un appel sont bloquées).",
      cancel: "Annuler",
      install: "Installer",
      installing: "Installation de {{pkg}}…",
      installingBody:
        "Exécution de `uv add`. Cela peut prendre une minute la première fois (les wheels d'extensions C compilent depuis les sources sur les machines lentes).",
      restartingTitle: "Redémarrage du serveur…",
      restartingBody:
        "Le serveur se remplace lui-même avec un interpréteur neuf pour que l'entry-point de la nouvelle compétence soit visible. ~5 secondes.",
      installedTitle: "Installée ✓",
      installedBody:
        "{{pkg}} est maintenant disponible. Ouvre l'onglet Compétences pour l'activer sur cette persona.",
      errorTitle: "Échec de l'installation",
      errorGeneric: "uv add a retourné une erreur. Consulte le log serveur.",
      restartTimedOutTitle: "Le serveur n'est pas revenu",
      restartTimedOutBody:
        "L'installation s'est terminée mais le serveur ne répond pas depuis 30 secondes. Consulte le log (~/Library/Logs/Huxley/huxley.log) — la nouvelle compétence peut avoir un setup cassé.",
      dismiss: "OK",
    },
    skillsSheet: {
      eyebrow: "Compétences",
      close: "Fermer",
      headline: "Tes compétences",
      tabs: {
        installed: "Installées",
        marketplace: "Marketplace",
      },
      installed: {
        loading: "Chargement…",
        empty:
          "Aucune compétence installée. Ajoute-en une avec `uv add huxley-skill-<nom>` et redémarre le serveur.",
      },
      card: {
        noDescription: "Aucune description fournie.",
      },
      marketplace: {
        loading: "Chargement du registre…",
        empty:
          "Le registre est vide. Soumets une PR à ma-r-s/huxley-registry pour ajouter une compétence.",
        retry: "Réessayer",
        staleHint:
          "Registre en cache — impossible d'atteindre le flux en direct.",
        installed: "Installée ✓",
        tierFirst: "Officielle",
        tierCommunity: "Communauté",
        tierExperimental: "Expérimentale",
      },
    },
  },
};

export default fr;
