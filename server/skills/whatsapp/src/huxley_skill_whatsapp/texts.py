"""Every word the model is given: tool descriptions, lines to say, and the
announcements of what came in. Spanish, English and French, worded like the
Telegram skill's so a persona can swap one for the other.

`{p}` is the skill's tool-name prefix, empty unless the persona also runs
Telegram (skill.py). A line in `LINES` is said as it is: `say()` wraps it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from huxley_messaging.contacts import lang_bucket

if TYPE_CHECKING:
    from huxley_skill_whatsapp.client import Message

TOOLS: dict[str, dict[str, str]] = {
    "es": {
        "send_message": (
            "Envía un mensaje de texto por WhatsApp a una persona de la lista de "
            "contactos. Úsalo cuando el usuario quiera mandar un recado escrito -- ej. "
            "'manda un mensaje a mi hija diciéndole que ya almorcé'. El mensaje llega "
            "al teléfono de la persona como un texto normal de WhatsApp. "
            "No lo manda todavía: te da la pregunta que debes hacerle. "
            "Contactos disponibles: {contacts}."
        ),
        "confirm_send": (
            "Manda el mensaje que acabas de leerle con `send_message`. Solo cuando haya "
            "contestado que sí a '¿Lo mando?'. Si dijo que no, o contestó otra cosa, no la "
            "llames: con un cambio, llama otra vez a `send_message`."
        ),
        "confirm_name": "Nombre (en minúsculas) del contacto del mensaje que aceptó.",
        "confirm_answer": "Lo que contestó, con sus palabras exactas, sin cambiarlas.",
        "send_name": "Nombre (en minúsculas) del contacto destinatario.",
        "send_text": "Texto del mensaje a enviar, hasta 4096 caracteres.",
        "read_messages": (
            "Lee los mensajes de WhatsApp que le llegaron de sus contactos en los últimos "
            "siete días, leídos o no: '¿qué mensajes tengo?', 'léeme los mensajes', '¿me "
            "escribió mi hija?'. Con `name`, solo los de esa persona."
        ),
        "read_name": "De quién: vacío para todos sus contactos, o el nombre de uno.",
        "play_voice_message": (
            "Pone el último mensaje de voz (audio, nota de voz) de WhatsApp que le mandó un "
            "contacto: 'pon el mensaje de voz', 'quiero oír el audio de mi hija', o cuando dice "
            "que sí a oírlo. Con `name`, el de esa persona; sin `name`, el último que llegó. "
            "Antes de llamarla di solo «Te lo pongo.»; suena en cuanto terminas de hablar."
        ),
        "play_name": "De quién: vacío para el último que llegó, o el nombre de un contacto.",
        "add_contact": (
            "Agrega o actualiza un contacto en la lista de WhatsApp. Úsalo cuando el usuario "
            "quiera guardar el número de alguien para poder enviarle mensajes más adelante. "
            "El nombre debe ser simple (ej. 'nieto', 'vecina', 'médico'). "
            "Contactos actuales: {contacts}."
        ),
        "add_name": "Nombre del contacto en minúsculas (ej. 'nieto').",
        "add_phone": (
            "El número tal como lo dijo el usuario: todos los dígitos, en orden, sin "
            "espacios ni guiones (ej. 3001234567). Si es de otro país, con + y el "
            "prefijo de ese país (ej. +34612345678 para España)."
        ),
        "country_code_hint": (
            " Código de país por defecto para esta persona: {cc}. Si el usuario da solo los "
            "dígitos locales, pásalos tal cual: el sistema pone {cc} y le lee el número "
            "guardado. Si dice que es de otro país, pon + y el prefijo de ese país."
        ),
        "remove_contact": (
            "Elimina un contacto de la lista de WhatsApp. Contactos actuales: {contacts}."
        ),
        "remove_name": "Nombre (en minúsculas) del contacto a eliminar.",
        "list_contacts": (
            "Lista todos los contactos de WhatsApp guardados. Úsalo cuando el usuario pregunte "
            "quiénes están en su lista o quiera ver sus contactos."
        ),
        "contacts_empty": "(ninguno)",
    },
    "en": {
        "send_message": (
            "Send a text message on WhatsApp to a contact from the list. Use when the user "
            "wants to send a written note -- e.g. 'text my daughter that I already had lunch'. "
            "The message arrives on their phone as a normal WhatsApp text. "
            "It isn't sent yet: you get the question to ask them. "
            "Available contacts: {contacts}."
        ),
        "confirm_send": (
            "Sends the message you just read out with `send_message`. Only once they answered "
            "yes to 'Shall I send it?'. If they said no, or anything else, don't call it: for "
            "a change, call `send_message` again."
        ),
        "confirm_name": "Contact name (lowercase) of the message they accepted.",
        "confirm_answer": "What they answered, in their exact words, unchanged.",
        "send_name": "Contact name (lowercase) to send the message to.",
        "send_text": "Body of the message, up to 4096 characters.",
        "read_messages": (
            "Reads the WhatsApp messages their contacts sent in the last seven days, read or "
            "not: 'what messages do I have?', 'read me my messages', 'did my daughter write?'. "
            "With `name`, only that person's."
        ),
        "read_name": "Whose: empty for all contacts, or one contact's name.",
        "play_voice_message": (
            "Plays the latest WhatsApp voice message (audio, voice note) a contact sent: 'play "
            "the voice message', 'I want to hear my daughter's audio', or when they say yes to "
            "hearing it. With `name`, that person's; without, the last one that came. Before "
            'calling it say only "Here it is."; it plays as soon as you stop talking.'
        ),
        "play_name": "Whose: empty for the last one that came, or a contact's name.",
        "add_contact": (
            "Add or update a contact in the WhatsApp list. Use when the user wants to save "
            "someone's number to message them later. The name should be simple (e.g. "
            "'grandson', 'neighbor', 'doctor'). Current contacts: {contacts}."
        ),
        "add_name": "Contact name in lowercase (e.g. 'grandson').",
        "add_phone": (
            "The number as the user said it: every digit, in order, no spaces or dashes "
            "(e.g. 2025550123). If it's from another country, with + and that country's "
            "prefix (e.g. +34612345678 for Spain)."
        ),
        "country_code_hint": (
            " Default country code for this persona: {cc}. If the user gives only the local "
            "digits, pass them as they are: the system adds {cc} and reads the saved number "
            "back to them. If they say it's from another country, put + and that country's "
            "prefix."
        ),
        "remove_contact": "Remove a contact from the WhatsApp list. Current contacts: {contacts}.",
        "remove_name": "Name (lowercase) of the contact to remove.",
        "list_contacts": (
            "List all saved WhatsApp contacts. Use when the user asks who is in their contact list."
        ),
        "contacts_empty": "(none)",
    },
    "fr": {
        "send_message": (
            "Envoie un message texte sur WhatsApp à un contact de la liste. À utiliser quand "
            "l'utilisateur veut envoyer un message écrit -- ex. 'envoie un message à ma fille "
            "pour lui dire que j'ai déjà mangé'. Le message arrive sur son téléphone comme un "
            "message WhatsApp normal. Il n'est pas encore envoyé : tu reçois la question à "
            "lui poser. Contacts disponibles : {contacts}."
        ),
        "confirm_send": (
            "Envoie le message que tu viens de lire avec `send_message`. Seulement quand la "
            "personne a répondu oui à « Je l'envoie ? ». Si elle a dit non, ou autre chose, "
            "ne l'appelle pas : pour un changement, rappelle `send_message`."
        ),
        "confirm_name": "Nom (en minuscules) du contact du message accepté.",
        "confirm_answer": "Ce qu'elle a répondu, dans ses mots exacts, sans les changer.",
        "send_name": "Nom du contact destinataire (en minuscules).",
        "send_text": "Corps du message, jusqu'à 4096 caractères.",
        "read_messages": (
            "Lit les messages WhatsApp reçus de ses contacts ces sept derniers jours, lus ou "
            "non : « quels messages j'ai ? », « lis-moi mes messages », « ma fille m'a "
            "écrit ? ». Avec `name`, seulement ceux de cette personne."
        ),
        "read_name": "De qui : vide pour tous ses contacts, ou le nom d'un contact.",
        "play_voice_message": (
            "Passe le dernier message vocal WhatsApp (audio, note vocale) envoyé par un "
            "contact : « passe le message vocal », « je veux écouter l'audio de ma fille », ou "
            "quand il dit oui pour l'écouter. Avec `name`, celui de cette personne ; sans, le "
            "dernier arrivé. Avant de l'appeler dis seulement « Le voici. » ; il démarre dès "
            "que tu as fini de parler."
        ),
        "play_name": "De qui : vide pour le dernier arrivé, ou le nom d'un contact.",
        "add_contact": (
            "Ajoute ou met à jour un contact dans la liste WhatsApp. À utiliser quand "
            "l'utilisateur veut sauvegarder le numéro de quelqu'un pour lui envoyer des "
            "messages. Le nom doit être simple (ex. 'petite-fille', 'voisine'). "
            "Contacts actuels : {contacts}."
        ),
        "add_name": "Nom du contact en minuscules (ex. 'petite-fille').",
        "add_phone": (
            "Le numéro tel que l'utilisateur l'a dit : tous les chiffres, dans l'ordre, sans "
            "espaces ni tirets (ex. 612345678). S'il est d'un autre pays, avec + et le préfixe "
            "de ce pays (ex. +34612345678 pour l'Espagne)."
        ),
        "country_code_hint": (
            " Code pays par défaut pour ce persona : {cc}. Si l'utilisateur ne donne que les "
            "chiffres locaux, passe-les tels quels : le système ajoute {cc} et lui relit le "
            "numéro enregistré. S'il dit qu'il est d'un autre pays, mets + et le préfixe de ce "
            "pays."
        ),
        "remove_contact": (
            "Supprime un contact de la liste WhatsApp. Contacts actuels : {contacts}."
        ),
        "remove_name": "Nom (en minuscules) du contact à supprimer.",
        "list_contacts": (
            "Liste tous les contacts WhatsApp enregistrés. À utiliser quand l'utilisateur "
            "demande qui est dans sa liste de contacts."
        ),
        "contacts_empty": "(aucun)",
    },
}

# Around a line that is said as it is. `ask` ends in a question: the model
# waits for the answer, then may act on it.
_SAY = {
    "es": (
        "[Aviso del sistema, no lo dijo el usuario.] Di en voz alta exactamente «{line}» "
        "No llames a ninguna herramienta{until}."
    ),
    "en": (
        '[System notice, not said by the user.] Say out loud exactly "{line}" Don\'t call '
        "any tool{until}."
    ),
    "fr": (
        "[Avis du système, l'utilisateur ne l'a pas dit.] Dis à voix haute exactement "
        "« {line} » N'appelle aucun outil{until}."
    ),
}
_UNTIL = {
    "es": " hasta que responda",
    "en": " until they answer",
    "fr": " avant qu'il réponde",
}

LINES: dict[str, dict[str, str]] = {
    "es": {
        # The service can't do it.
        "down": "Ahora mismo no puedo usar WhatsApp. Prueba otra vez en un rato.",
        "not_connected": "WhatsApp no tiene conexión en este momento. Prueba otra vez en un rato.",
        "unlinked": "Tu WhatsApp se desvinculó. Alguien tiene que volver a vincularlo conmigo.",
        "unconfigured": "WhatsApp todavía no está configurado conmigo. Alguien tiene que hacerlo.",
        # One message.
        "not_on_whatsapp": "El número que tengo de {name} no tiene WhatsApp. ¿Me dices otro?",
        "send_ask": "Le escribo a {name}: {text} ¿Lo mando?",
        "send_ask_again": "Le escribo a {name}: {text} Dime sí o no: ¿lo mando?",
        "send_nothing": "No tengo ningún mensaje listo. ¿A quién le escribo, y qué le digo?",
        "send_dropped": "Listo, no lo mandé.",
        "sent_already": "Ese mensaje ya se lo mandé a {name}.",
        "send_unsure": "No sé si el mensaje a {name} alcanzó a salir. ¿Lo mando otra vez?",
        "send_failed": "No pude mandarle el mensaje a {name}. ¿Lo intento otra vez?",
        "read_none": "No tienes mensajes de {who} en los últimos siete días.",
        "voice_none": "No tienes mensajes de voz de {who} en los últimos siete días.",
        "voice_failed": "No pude poner el mensaje de voz de {name}. Prueba otra vez en un rato.",
        "voice_over": "Ese fue el mensaje de voz de {name}, de {when}. ¿Quieres responderle?",
    },
    "en": {
        "down": "I can't use WhatsApp right now. Try again in a while.",
        "not_connected": "WhatsApp has no connection right now. Try again in a while.",
        "unlinked": "Your WhatsApp got unlinked. Someone has to link it to me again.",
        "unconfigured": "WhatsApp isn't set up with me yet. Someone has to do it.",
        "not_on_whatsapp": "The number I have for {name} isn't on WhatsApp. Can you give me another?",
        "send_ask": "To {name}: {text} Shall I send it?",
        "send_ask_again": "To {name}: {text} Say yes or no: shall I send it?",
        "send_nothing": "I have no message ready. Who is it for, and what shall I say?",
        "send_dropped": "All right, I didn't send it.",
        "sent_already": "I already sent that one to {name}.",
        "send_unsure": "I don't know if the message to {name} went out. Shall I send it again?",
        "send_failed": "I couldn't send the message to {name}. Shall I try again?",
        "read_none": "You have no messages from {who} in the last seven days.",
        "voice_none": "You have no voice messages from {who} in the last seven days.",
        "voice_failed": "I couldn't play {name}'s voice message. Try again in a while.",
        "voice_over": "That was {name}'s voice message, from {when}. Do you want to reply?",
    },
    "fr": {
        "down": "Je ne peux pas utiliser WhatsApp pour le moment. Réessaie dans un moment.",
        "not_connected": "WhatsApp n'a pas de connexion pour le moment. Réessaie dans un moment.",
        "unlinked": "Ton WhatsApp s'est dissocié. Quelqu'un doit l'associer de nouveau avec moi.",
        "unconfigured": "WhatsApp n'est pas encore configuré avec moi. Quelqu'un doit le faire.",
        "not_on_whatsapp": (
            "Le numéro que j'ai de {name} n'est pas sur WhatsApp. Tu m'en donnes un autre ?"
        ),
        "send_ask": "J'écris à {name} : {text} Je l'envoie ?",
        "send_ask_again": "J'écris à {name} : {text} Dis-moi oui ou non : je l'envoie ?",
        "send_nothing": "Je n'ai aucun message prêt. C'est pour qui, et je dis quoi ?",
        "send_dropped": "D'accord, je ne l'ai pas envoyé.",
        "sent_already": "Ce message, je l'ai déjà envoyé à {name}.",
        "send_unsure": "Je ne sais pas si le message à {name} est parti. Je le renvoie ?",
        "send_failed": "Je n'ai pas pu envoyer le message à {name}. Je réessaie ?",
        "read_none": "Tu n'as pas de messages de {who} ces sept derniers jours.",
        "voice_none": "Tu n'as pas de messages vocaux de {who} ces sept derniers jours.",
        "voice_failed": (
            "Je n'ai pas pu passer le message vocal de {name}. Réessaie dans un moment."
        ),
        "voice_over": "C'était le message vocal de {name}, de {when}. Tu veux lui répondre ?",
    },
}

STRINGS: dict[str, dict[str, str]] = {
    "es": {
        "read_everyone": "tus contactos",
        "read_then": (
            "[Aviso del sistema: estos son sus mensajes de WhatsApp, del más reciente al más "
            "antiguo.] Léeselos al usuario tal cual, en ese orden: de quién es cada uno, cuándo "
            "llegó y lo que dice, sin resumir ni agregar nada. No llames a ninguna herramienta."
        ),
        "read_then_voice": (
            "[Aviso del sistema: estos son sus mensajes de WhatsApp, del más reciente al más "
            "antiguo.] Léeselos al usuario tal cual, en ese orden: de quién es cada uno, cuándo "
            "llegó y lo que dice, sin resumir ni agregar nada. Al final pregúntale si quiere oír "
            "el mensaje de voz de {name}; solo si dice que sí, llama a {p}play_voice_message con "
            'name "{key}".'
        ),
        "one_at_a_time": (
            "Un mensaje a la vez. Haz ahora solo la pregunta del mensaje para {first}. Cuando "
            "conteste, llama a `{p}send_message` con el de {second}."
        ),
        "empty_message": "El mensaje está vacío. Dime qué quieres decirle a esa persona.",
        "too_long": (
            "El mensaje es muy largo ({chars} caracteres; el máximo es 4096). "
            "Acórtalo o divídelo en varios mensajes."
        ),
        "contact_missing": (
            "No tengo a '{name}' en la lista de contactos. Contactos conocidos: {known}"
        ),
        "contacts_none": "(ninguno)",
        "contact_saved": (
            "[Aviso del sistema: {name} quedó guardado con este número.] Di en voz alta "
            "exactamente «Guardé a {name} con el número {digits}. ¿Está bien?» No llames a "
            "ninguna herramienta hasta que responda; si dice que no, pídele el número otra vez y "
            "vuelve a llamar a {p}add_contact con el mismo nombre."
        ),
        "phone_unclear": (
            "[Aviso del sistema: ese número no puede existir (le falta o le sobra un dígito); no "
            "se guardó nada.] Di en voz alta exactamente «No me quedó bien el número de {name}: "
            "escuché {digits}. ¿Me lo dices otra vez, despacio?» No llames a ninguna herramienta "
            "hasta que lo repita."
        ),
        "phone_unheard": (
            "[Aviso del sistema: no llegó ningún número; no se guardó nada.] Di en voz alta "
            "exactamente «No entendí el número de {name}. ¿Me lo dices otra vez, despacio?» No "
            "llames a ninguna herramienta hasta que lo repita."
        ),
        "contact_not_found_remove": "No tengo a '{name}' en la lista de contactos.",
    },
    "en": {
        "read_everyone": "your contacts",
        "read_then": (
            "[System notice: these are their WhatsApp messages, newest first.] Read them to the "
            "user as they are, in that order: who sent each one, when it arrived and what it "
            "says, without summarizing or adding anything. Don't call any tool."
        ),
        "read_then_voice": (
            "[System notice: these are their WhatsApp messages, newest first.] Read them to the "
            "user as they are, in that order: who sent each one, when it arrived and what it "
            "says, without summarizing or adding anything. At the end ask if they want to hear "
            "{name}'s voice message; only if they say yes, call {p}play_voice_message with name "
            '"{key}".'
        ),
        "one_at_a_time": (
            "One message at a time. Ask now only about the one for {first}. Once they answer, "
            "call `{p}send_message` with the one for {second}."
        ),
        "empty_message": "The message is empty. Tell me what you want to say.",
        "too_long": (
            "The message is too long ({chars} characters; the limit is 4096). "
            "Shorten it or split it into several messages."
        ),
        "contact_missing": "I don't have '{name}' in the contact list. Known contacts: {known}",
        "contacts_none": "(none)",
        "contact_saved": (
            '[System notice: {name} is saved with this number.] Say out loud exactly "I saved '
            "{name} with the number {digits}. Is that right?\" Don't call any tool until they "
            "answer; if they say no, ask for the number again and call {p}add_contact again with "
            "the same name."
        ),
        "phone_unclear": (
            "[System notice: that number can't exist (a digit missing or extra); nothing was "
            "saved.] Say out loud exactly \"I didn't get {name}'s number right: I heard {digits}. "
            "Can you say it again, slowly?\" Don't call any tool until they repeat it."
        ),
        "phone_unheard": (
            "[System notice: no number came through; nothing was saved.] Say out loud exactly "
            "\"I didn't catch {name}'s number. Can you say it again, slowly?\" Don't call any "
            "tool until they repeat it."
        ),
        "contact_not_found_remove": "I don't have '{name}' in the contacts list.",
    },
    "fr": {
        "read_everyone": "tes contacts",
        "read_then": (
            "[Avis du système : voici ses messages WhatsApp, du plus récent au plus ancien.] "
            "Lis-les-lui tels quels, dans cet ordre : de qui est chacun, quand il est arrivé et "
            "ce qu'il dit, sans résumer ni rien ajouter. N'appelle aucun outil."
        ),
        "read_then_voice": (
            "[Avis du système : voici ses messages WhatsApp, du plus récent au plus ancien.] "
            "Lis-les-lui tels quels, dans cet ordre : de qui est chacun, quand il est arrivé et "
            "ce qu'il dit, sans résumer ni rien ajouter. À la fin demande-lui s'il veut écouter "
            "le message vocal de {name} ; seulement s'il dit oui, appelle {p}play_voice_message "
            'avec name "{key}".'
        ),
        "one_at_a_time": (
            "Un message à la fois. Pose maintenant seulement la question du message pour "
            "{first}. Quand il aura répondu, appelle `{p}send_message` avec celui pour {second}."
        ),
        "empty_message": "Le message est vide. Dis-moi ce que tu veux lui dire.",
        "too_long": (
            "Le message est trop long ({chars} caractères ; le maximum est 4096). "
            "Raccourcis-le ou divise-le."
        ),
        "contact_missing": (
            "Je n'ai pas '{name}' dans la liste de contacts. Contacts connus : {known}"
        ),
        "contacts_none": "(aucun)",
        "contact_saved": (
            "[Avis du système : {name} est enregistré avec ce numéro.] Dis à voix haute "
            "exactement « J'ai enregistré {name} avec le numéro {digits}. C'est bien ça ? » "
            "N'appelle aucun outil avant qu'il réponde ; s'il dit non, redemande-lui le numéro et "
            "rappelle {p}add_contact avec le même nom."
        ),
        "phone_unclear": (
            "[Avis du système : ce numéro ne peut pas exister (un chiffre manque ou est en "
            "trop) ; rien n'a été enregistré.] Dis à voix haute exactement « Je n'ai pas bien eu "
            "le numéro de {name} : j'ai entendu {digits}. Tu me le redis, lentement ? » "
            "N'appelle aucun outil avant qu'il le répète."
        ),
        "phone_unheard": (
            "[Avis du système : aucun numéro n'est arrivé ; rien n'a été enregistré.] Dis à voix "
            "haute exactement « Je n'ai pas compris le numéro de {name}. Tu me le redis, "
            "lentement ? » N'appelle aucun outil avant qu'il le répète."
        ),
        "contact_not_found_remove": "Je n'ai pas '{name}' dans la liste de contacts.",
    },
}

# What each kind of message is, in words; `seconds` and a caption are added.
_KINDS = {
    "es": {
        "voice": "un mensaje de voz",
        "image": "una foto",
        "video": "un video",
        "document": "un documento",
        "sticker": "un sticker",
        "other": "un mensaje que no puedo leer",
        "seconds": "{what} de {n} segundos",
        "minutes": "{what} de {n} minutos",
        "minute": "{what} de un minuto",
        "caption": "{what} que dice {text}",
        "quote": "'{text}'",
        "and": " y ",
    },
    "en": {
        "voice": "a voice message",
        "image": "a photo",
        "video": "a video",
        "document": "a document",
        "sticker": "a sticker",
        "other": "a message I can't read",
        "seconds": "{what} of {n} seconds",
        "minutes": "{what} of {n} minutes",
        "minute": "{what} of one minute",
        "caption": "{what} that says {text}",
        "quote": "'{text}'",
        "and": " and ",
    },
    "fr": {
        "voice": "un message vocal",
        "image": "une photo",
        "video": "une vidéo",
        "document": "un document",
        "sticker": "un autocollant",
        "other": "un message que je ne peux pas lire",
        "seconds": "{what} de {n} secondes",
        "minutes": "{what} de {n} minutes",
        "minute": "{what} d'une minute",
        "caption": "{what} qui dit {text}",
        "quote": "« {text} »",
        "and": " et ",
    },
}

# What came in: one short line for all of it (`who wrote, shall I read it`),
# and what the model reads if he says yes. The messages go along because a
# model told only that there are some has had nothing to read (Telegram,
# 2026-04-24).
_CAME = {
    "es": {
        "text_one": "Te escribió {names} por WhatsApp, ¿te leo el mensaje?",
        "text_many": "Te escribió {names} por WhatsApp, ¿te leo los mensajes?",
        "text_senders": "Te escribieron {names} por WhatsApp, ¿te leo los mensajes?",
        "voice": "{names} te mandó {what} por WhatsApp, ¿te lo pongo?",
        "other": "{names} te mandó {what} por WhatsApp, ¿quieres responderle?",
        "more_names": "{n} personas más",
        "prompt": (
            "[Aviso del sistema, no lo dijo el usuario.] Di en voz alta exactamente «{line}» "
            "y espera su respuesta, sin decir nada más ni llamar a ninguna herramienta."
        ),
        "read": (
            " Si dice que sí, léeselos tal cual, en este orden, sin resumir ni inventar qué "
            "contienen los que no son texto: {joined}."
        ),
        "play": (
            " Para ponerle un mensaje de voz, si dice que sí, llama a {p}play_voice_message con "
            "name {keys}."
        ),
        "cut": (
            " Lo que termina en «…» está cortado: si quiere oírlo completo, usa {p}read_messages."
        ),
        "from": "de {name}, {items}",
        "from_more": "de {name}, los últimos de {n}: {items}",
        "at": "{item} ({when})",
        "or": " o ",
    },
    "en": {
        "text_one": "{names} wrote to you on WhatsApp, shall I read you the message?",
        "text_many": "{names} wrote to you on WhatsApp, shall I read you the messages?",
        "text_senders": "{names} wrote to you on WhatsApp, shall I read you the messages?",
        "voice": "{names} sent you {what} on WhatsApp, shall I play it?",
        "other": "{names} sent you {what} on WhatsApp, do you want to reply?",
        "more_names": "{n} more people",
        "prompt": (
            '[System notice, not said by the user.] Say out loud exactly "{line}" and wait for '
            "their answer, saying nothing else and calling no tool."
        ),
        "read": (
            " If they say yes, read them as they are, in this order, without summarizing or "
            "making up what the ones that aren't text contain: {joined}."
        ),
        "play": (
            " To play a voice message, if they say yes, call {p}play_voice_message with name "
            "{keys}."
        ),
        "cut": (' What ends in "…" is cut: if they want to hear it whole, use {p}read_messages.'),
        "from": "from {name}, {items}",
        "from_more": "from {name}, the last of {n}: {items}",
        "at": "{item} ({when})",
        "or": " or ",
    },
    "fr": {
        "text_one": "{names} t'a écrit sur WhatsApp, je te lis le message ?",
        "text_many": "{names} t'a écrit sur WhatsApp, je te lis les messages ?",
        "text_senders": "{names} t'ont écrit sur WhatsApp, je te lis les messages ?",
        "voice": "{names} t'a envoyé {what} sur WhatsApp, je te le passe ?",
        "other": "{names} t'a envoyé {what} sur WhatsApp, tu veux lui répondre ?",
        "more_names": "{n} autres personnes",
        "prompt": (
            "[Avis du système, l'utilisateur ne l'a pas dit.] Dis à voix haute exactement "
            "« {line} » et attends sa réponse, sans rien dire d'autre ni appeler d'outil."
        ),
        "read": (
            " S'il dit oui, lis-les tels quels, dans cet ordre, sans résumer ni inventer ce que "
            "contiennent ceux qui ne sont pas du texte : {joined}."
        ),
        "play": (
            " Pour lui passer un message vocal, s'il dit oui, appelle {p}play_voice_message avec "
            "name {keys}."
        ),
        "cut": (
            " Ce qui finit par « … » est coupé : s'il veut l'entendre en entier, utilise "
            "{p}read_messages."
        ),
        "from": "de {name}, {items}",
        "from_more": "de {name}, les derniers de {n} : {items}",
        "at": "{item} ({when})",
        "or": " ou ",
    },
}

# A long message is cut in an announcement; `read_messages` gives it whole.
_PREVIEW_CHARS = 300
_PER_SENDER = 5
_NAMES = 3


def say(key: str, language: str, /, **fmt: object) -> str:
    """The instruction to say the line `key`, word for word."""
    lang = lang_bucket(language)
    line = LINES[lang][key].format(**fmt)
    until = _UNTIL[lang] if line.rstrip().endswith("?") else ""
    return _SAY[lang].format(line=line, until=until)


def text(key: str, language: str, /, **fmt: object) -> str:
    return STRINGS[lang_bucket(language)][key].format(**fmt)


def describe(message: Message, language: str, *, quote: bool, limit: int | None = None) -> str:
    """One message in words: its text (quoted if asked), or what it is, how
    long it lasts and its caption. Never what a photo or a note contains."""
    words = _KINDS[lang_bucket(language)]
    body = message.text
    if limit is not None and len(body) > limit:
        body = body[: limit - 1].rstrip() + "…"
    if message.kind == "text":
        return words["quote"].format(text=body) if quote else body
    what = words[message.kind]
    if message.seconds is not None and message.kind in ("voice", "video"):
        minutes = round(message.seconds / 60)
        if message.seconds < 60:
            what = words["seconds"].format(what=what, n=message.seconds)
        elif minutes == 1:
            what = words["minute"].format(what=what)
        else:
            what = words["minutes"].format(what=what, n=minutes)
    if body and message.kind != "voice":
        what = words["caption"].format(what=what, text=words["quote"].format(text=body))
    return what


def _join(parts: list[str], lang: str) -> str:
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + _KINDS[lang]["and"] + parts[-1]


class Sender(NamedTuple):
    name: str  # as it is said
    key: str  # as the tools know it
    messages: list[tuple[Message, str]]  # oldest first, with when each came


def came_prompt(senders: list[Sender], language: str, prefix: str) -> str:
    """The announcement of everything he hasn't heard about yet: one short
    line, however much it is."""
    lang = lang_bucket(language)
    t = _CAME[lang]
    everything = [m for sender in senders for m, _ in sender.messages]
    voices = list(
        dict.fromkeys(s.key for s in senders if any(m.kind == "voice" for m, _ in s.messages))
    )
    names = [s.name for s in senders]
    if len(names) > _NAMES:
        names = [*names[: _NAMES - 1], t["more_names"].format(n=len(names) - _NAMES + 1)]
    only = everything[0] if len(everything) == 1 else None
    readable = any(m.text and m.kind != "voice" for m in everything)
    if len(senders) > 1:
        key = "text_senders"
    elif only is None:
        key = "text_many"
    elif only.kind == "voice":
        key = "voice"
    else:
        key = "text_one" if readable else "other"
    what = describe(only, lang, quote=True) if only is not None else ""
    prompt = t["prompt"].format(line=t[key].format(names=_join(names, lang), what=what))
    if key not in ("voice", "other"):
        chunks = []
        for sender in senders:
            last = sender.messages[-_PER_SENDER:]
            items = [
                t["at"].format(item=describe(m, lang, quote=True, limit=_PREVIEW_CHARS), when=when)
                for m, when in last
            ]
            template = t["from"] if len(last) == len(sender.messages) else t["from_more"]
            chunks.append(
                template.format(name=sender.name, n=len(sender.messages), items=_join(items, lang))
            )
        prompt += t["read"].format(joined="; ".join(chunks))
        if any(len(m.text) > _PREVIEW_CHARS for m in everything):
            prompt += t["cut"].format(p=prefix)
    if voices:
        prompt += t["play"].format(p=prefix, keys=t["or"].join(f'"{k}"' for k in voices))
    return prompt
