// Spanish UI catalog — mirrors `en.ts` one key at a time.
const es = {
  translation: {
    orbStatus: {
      idle: "Mantén pulsado para hablar",
      listening: "Escuchando — suelta para enviar",
      thinking: "Enviado — esperando respuesta",
      speaking: "Respondiendo",
      live: "En vivo — mantén para terminar",
      playing: "Reproduciendo…",
      error: "Reconectando…",
      paused: "En pausa",
      wake: "Conectando",
      notReady: "El servidor no está listo — revisa el log",
    },
    orbHint: "Mantén el círculo pulsado. O mantén espacio.",
    call: {
      talkingWith: "Hablando con {{who}}",
    },
    mic: {
      cannotOpen: "No pude abrir el micrófono para la llamada",
      accessDenied: "Micrófono denegado — revisa los permisos del navegador",
      pressAgain: "Micrófono listo — suelta y vuelve a presionar",
      needsHttps:
        "Sin micrófono en esta dirección: los navegadores solo lo permiten con https. Abre el enlace https de Huxley.",
    },
    header: {
      sessions: "Sesiones",
      device: "Dispositivo",
      connRetrying: "reconectando…",
    },
    sessionDetail: {
      title: "Transcripción",
      recent: "Conversación",
      back: "Volver",
      loading: "Cargando…",
      empty: "Sin turnos registrados.",
      user: "Usuario",
      assistant: "Asistente",
      delete: "Eliminar",
      confirmDelete: "¿Eliminar esta conversación? No se puede deshacer.",
    },
    sessions: {
      title: "Conversaciones",
      recent: "Recientes",
      empty: "Todavía nada — mantén pulsada la esfera para empezar.",
      loading: "Cargando…",
      live: "en curso",
      noTranscript: "(sin transcripción)",
      turnsCount_one: "{{count}} turno",
      turnsCount_other: "{{count}} turnos",
      when: {
        todayAt: "Hoy, {{time}}",
        yesterday: "Ayer",
      },
    },
    logs: {
      title: "Registros",
      recent: "Sesión actual",
      empty: "Aún no hay eventos — inicia un turno o envía un client_event.",
      clear: "Limpiar",
      statusTag: "estado",
    },
    device: {
      title: "Dispositivo",
      headline: "Tu Huxley",
      connected: "Conectado",
      offline: "Sin conexión",
      close: "Cerrar",
      sections: {
        appearance: "Apariencia",
        language: "Idioma",
        persona: "Persona",
        skills: "Habilidades",
        maintenance: "Mantenimiento",
      },
      persona: {
        disabledHint:
          "Termina la llamada o el audio actual primero — cambiar de persona cierra la conexión activa.",
      },
      skills: {
        manage: "Administrar habilidades",
        loading: "Cargando…",
        none: "Ninguna instalada",
        summary: "{{enabled}} de {{total}} activas",
      },
      appearance: {
        accent: "Acento",
        typeface: "Tipografía",
        orbPersonality: "Personalidad de la esfera",
        theme: "Tema",
        themeLight: "Claro",
        themeLightDesc: "Coral cálido",
        themeDark: "Oscuro",
        themeDarkDesc: "Nocturno",
        themeAuto: "Automático",
        themeAutoDesc: "Según el sistema",
        expr: {
          subtle: "Sutil",
          natural: "Natural",
          expressive: "Expresiva",
        },
        fontPair: {
          instrument: "Serif cálida",
          fraunces: "Editorial",
          "all-sans": "Limpia y moderna",
          mono: "Terminal",
        },
        accents: {
          coral: "Coral",
          amber: "Ámbar",
          clay: "Arcilla",
          rose: "Rosa",
          plum: "Ciruela",
          moss: "Musgo",
        },
      },
      maintenance: {
        reloadSkills: "Recargar skills",
        restartServer: "Reiniciar servidor",
        viewLogs: "Ver logs",
      },
    },
    // OpenAI refuses and only the owner can fix it (useWs Problem).
    problem: {
      key: "OpenAI no acepta la clave de este Huxley. En el computador donde corre, escribe: huxley-users key",
      credit:
        "Tu cuenta de OpenAI no tiene saldo. Agrega saldo en platform.openai.com.",
      limit:
        "Tu cuenta de OpenAI llegó a su límite de gasto. Puedes subirlo en platform.openai.com.",
      config:
        "OpenAI rechazó la configuración de este Huxley (un ajuste, una herramienta o el modelo). El registro del servidor dice cuál: session.config_rejected.",
      guest:
        "Huxley no puede responder ahora. Avísale a quien te envió el enlace.",
    },
    skills: {
      turningOn: "Activando…",
      turningOff: "Desactivando…",
      offHint:
        "Puedes llenar esto antes de activarla. Guardar los ajustes la activa.",
      // What each shipped skill does, for someone who never read a manual.
      plain: {
        audiobooks:
          "Te lee audiolibros y recuerda dónde ibas. Pon los archivos en la carpeta huxley-books del computador donde corre Huxley.",
        news: "El clima y las noticias del día, para donde estés.",
        phone:
          "Te recuerda cargar tu teléfono Android. Necesita la app acompañante de Huxley en el teléfono.",
        radio: "Pone emisoras de radio. Trae unas cuantas: pregunta cuáles.",
        rides:
          "Pide un Uber cuando dices que sí al precio. Hay que prepararlo en el computador donde corre Huxley.",
        reminders:
          "Te recuerda algo en un día y una hora, una vez o siempre. Lo oyes mientras la app está abierta.",
        search: "Busca en internet y te cuenta lo que encontró.",
        spotify:
          "Pone tu Spotify. Necesita Premium y configurarse en el computador donde corre Huxley.",
        stocks:
          "Precios de acciones. Necesita una clave gratis de alphavantage.co.",
        system: "Dice la hora y cambia el volumen.",
        telegram:
          "Mensajes y llamadas con tus contactos de Telegram. Hay que configurarlo en el computador donde corre Huxley.",
        timers: "Te avisa cuando pasen diez minutos, o el tiempo que digas.",
        whatsapp:
          "Mensajes y notas de voz con tus contactos de WhatsApp. Hay que configurarlo en el computador donde corre Huxley.",
      },
      detailEyebrow: "Habilidad",
      back: "Atrás",
      enabled: "Activa",
      disabled: "Inactiva",
      noConfig:
        "Aquí no hay nada que ajustar. Si necesita una cuenta o una clave, su guía explica cómo.",
      guide: "Leer la guía",
      dataSchemaVersion: "Versión del esquema de datos",
      entryPointName: "Nombre del entry-point",
      secretSet: "Configurado ✓",
      secretNotSet: "Sin configurar",
      default: "Por defecto",
      unset: "Sin configurar",
      secretBadge: "Secreto",
      toggleAria: "Cambiar habilidad",
      save: "Guardar",
      saving: "Guardando…",
      cancel: "Cancelar",
      unsavedHint: "Cambios sin guardar.",
      savedHint: "Todos los cambios guardados.",
      savingHint: "Guardando — aplicando cambios…",
      writesDisabledHint:
        "Editar habilidades interrumpe una llamada o reproducción activa. Espera a que termine y luego haz los cambios.",
      secretSave: "Guardar secreto",
      secretUpdate: "Actualizar",
      secretClear: "Borrar",
      secretPlaceholder: "Pega el valor del secreto",
    },
    install: {
      confirmTitle: "¿Instalar {{name}}?",
      noTagline: "Sin descripción.",
      warning:
        "Esto ejecutará `uv add {{pkg}}` y reiniciará el servidor. Las llamadas o audio activos se conservan (la instalación durante una llamada está bloqueada).",
      cancel: "Cancelar",
      install: "Instalar",
      installing: "Instalando {{pkg}}…",
      installingBody:
        "Ejecutando `uv add`. Puede tardar un minuto la primera vez (las wheels con extensiones C se compilan desde fuente en máquinas lentas).",
      restartingTitle: "Reiniciando servidor…",
      restartingBody:
        "El servidor se está reemplazando con un intérprete nuevo para que el entry-point de la nueva habilidad sea visible. ~5 segundos.",
      installedTitle: "Instalado ✓",
      installedBody:
        "{{pkg}} ya está disponible. Abre la pestaña Habilidades para activarla en esta persona.",
      errorTitle: "Instalación falló",
      errorGeneric: "uv add devolvió un error. Revisa el log del servidor.",
      restartTimedOutTitle: "El servidor no volvió",
      restartTimedOutBody:
        "La instalación terminó pero el servidor no responde después de 30 segundos. Revisa el log (~/Library/Logs/Huxley/huxley.log) — la nueva habilidad puede tener un setup roto.",
      dismiss: "Listo",
    },
    skillsSheet: {
      eyebrow: "Habilidades",
      close: "Cerrar",
      headline: "Tus habilidades",
      tabs: {
        installed: "Instaladas",
        marketplace: "Marketplace",
      },
      installed: {
        loading: "Cargando…",
        empty:
          "No hay habilidades instaladas. Agrega una con `uv add huxley-skill-<nombre>` y reinicia el servidor.",
      },
      card: {
        noDescription: "Sin descripción.",
      },
      marketplace: {
        loading: "Cargando registro…",
        empty:
          "El registro está vacío. Envía un PR a ma-r-s/huxley-registry para agregar una habilidad.",
        retry: "Reintentar",
        staleHint:
          "Mostrando registro en caché — no se pudo conectar al feed en vivo.",
        installed: "Instalada ✓",
        tierFirst: "Oficial",
        tierCommunity: "Comunidad",
        tierExperimental: "Experimental",
      },
    },
  },
};

export default es;
