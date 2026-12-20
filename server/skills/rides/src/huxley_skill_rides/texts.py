"""What the rides skill says, in English and Spanish.

Lines go to the model as `say` in a tool result (it says them as given) or
inside an announcement prompt. Every failure has a line: nothing fails
silently.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from huxley_sdk import ToolDefinition

if TYPE_CHECKING:
    from huxley_skill_rides.service import Car

_LINES: dict[str, dict[str, str]] = {
    "en": {
        "quote": "{ride} from {pickup} to {destination}: {price}, pickup in {wait}. Book it?",
        "quote_no_eta": "{ride} from {pickup} to {destination}: {price}. Book it?",
        "quote_again": "Just to be sure: {ride} to {destination} for {price}. Book it?",
        "price_changed": "The price changed: {ride} to {destination} is now {price}. Book it?",
        "over_cap": "{ride} from {pickup} to {destination} costs {price}, more than your {cap} limit, so I won't book it here.",
        "not_offered": "Uber has no {asked} there right now. It has {offered}.",
        "nothing_offered": "Uber has no rides from there right now.",
        "no_location": "I couldn't get your location. Where should it pick you up?",
        "location_denied": "The watch isn't allowed to share your location. Allow it for Huxley in the watch's settings, or tell me where to pick you up.",
        "no_place": "I couldn't find {query} near you on Uber. Can you say it another way?",
        "choose": "I found {places}. Which one?",
        "slow": "Uber is taking too long to answer. Try again in a moment, or use the Uber app.",
        "signed_out": "Uber signed me out, so I can't order rides until you sign in again on your computer.",
        "challenge": "Uber wants a check I can't do. Use the Uber app for this one.",
        "no_browser": "Rides aren't set up on this server: the browser isn't installed.",
        "failed": "Something went wrong with Uber. Use the Uber app for this one.",
        "busy": "I'm still on the last Uber request. Ask me again in a moment.",
        "trip_open": "You already have a ride. {status}",
        "nothing_to_book": "There's no price waiting for a yes. Tell me where you want to go and I'll check it.",
        "quote_stale": "That price is too old now. Shall I check it again?",
        "not_booked": "OK, I won't book it.",
        "booking": "Booking it. I'll tell you when a driver takes it.",
        "book_unknown": "I asked Uber for the ride but couldn't see what happened. I'm checking and will tell you. Don't order another one meanwhile.",
        "s_searching": "Uber is still looking for a driver.",
        "s_searching_again": "Your driver cancelled; Uber is looking for another one.",
        "s_matched": "{driver} is coming in a {car}, {wait} away.",
        "s_near": "{driver} is about a minute away: {car}.",
        "s_matched_no_eta": "{driver} is coming in a {car}.",
        "s_arrived": "Your driver is here: {car}.",
        "s_arrived_ago": "Your driver got there {ago} minutes ago: {car}.",
        "s_on_trip": "You're on your way, about {wait} to go.",
        "s_on_trip_no_eta": "You're on your way.",
        "s_finished": "You've arrived.",
        "s_finished_fare": "You've arrived. The fare was {fare}.",
        "s_no_driver": "Uber couldn't find a driver. Want me to try again?",
        "s_cancelled": "Your ride was cancelled.",
        "s_gone": "Uber doesn't show your ride anymore, so it may have been cancelled. Check the Uber app.",
        "s_failed": "I don't see the ride at Uber, so it may not have gone through. Check the Uber app.",
        "s_unknown": "I lost track of the ride. Check the Uber app.",
        "no_trip": "You don't have a ride right now.",
        "pin": " Your PIN is {pin}.",
        "cancel_ask_free": "Cancel your ride? It's free right now.",
        "cancel_ask_fee": "Cancel your ride? Uber will charge {fee}.",
        "cancel_fee_now": "Cancelling now costs {fee}. Cancel anyway?",
        "cancelled": "Cancelled.",
        "not_cancelled": "OK, the ride stays.",
        "cancel_not_here": "I can't cancel from here yet. Cancel it in the Uber app.",
        "no_trip_to_cancel": "You don't have a ride to cancel.",
        "announce": "Tell the user this about their Uber ride, in one short sentence, nothing else: {line}",
        "here": "where you are",
        "joiner": " and ",
    },
    "es": {
        "quote": "{ride} desde {pickup} hasta {destination}: {price}, lo recogen en {wait}. ¿Lo pido?",
        "quote_no_eta": "{ride} desde {pickup} hasta {destination}: {price}. ¿Lo pido?",
        "quote_again": "Para estar seguro: {ride} hasta {destination} por {price}. ¿Lo pido?",
        "price_changed": "El precio cambió: {ride} hasta {destination} ahora cuesta {price}. ¿Lo pido?",
        "over_cap": "{ride} desde {pickup} hasta {destination} cuesta {price}, más que tu límite de {cap}, así que no lo pido desde aquí.",
        "not_offered": "Uber no tiene {asked} ahí ahora. Tiene {offered}.",
        "nothing_offered": "Uber no tiene carros desde ahí ahora.",
        "no_location": "No pude saber dónde estás. ¿Dónde te recogen?",
        "location_denied": "El reloj no tiene permiso para compartir tu ubicación. Dale permiso a Huxley en los ajustes del reloj, o dime dónde te recogen.",
        "no_place": "No encontré {query} cerca de ti en Uber. ¿Me lo dices de otra forma?",
        "choose": "Encontré {places}. ¿Cuál?",
        "slow": "Uber se está demorando mucho. Intenta en un momento, o usa la app de Uber.",
        "signed_out": "Uber me cerró la sesión; no puedo pedir carros hasta que vuelvas a entrar desde tu computador.",
        "challenge": "Uber pide una verificación que no puedo hacer. Usa la app de Uber para este.",
        "no_browser": "Los viajes no están listos en este servidor: falta el navegador.",
        "failed": "Algo salió mal con Uber. Usa la app de Uber para este.",
        "busy": "Todavía estoy con lo último de Uber. Pregúntame en un momento.",
        "trip_open": "Ya tienes un viaje. {status}",
        "nothing_to_book": "No hay un precio esperando un sí. Dime adónde vas y lo consulto.",
        "quote_stale": "Ese precio ya está viejo. ¿Lo consulto otra vez?",
        "not_booked": "Listo, no lo pido.",
        "booking": "Lo estoy pidiendo. Te aviso cuando un conductor lo tome.",
        "book_unknown": "Le pedí el viaje a Uber pero no pude ver qué pasó. Estoy revisando y te aviso. No pidas otro mientras tanto.",
        "s_searching": "Uber todavía está buscando conductor.",
        "s_searching_again": "Tu conductor canceló; Uber está buscando otro.",
        "s_matched": "{driver} viene en un {car}, a {wait}.",
        "s_near": "{driver} está a un minuto: {car}.",
        "s_matched_no_eta": "{driver} viene en un {car}.",
        "s_arrived": "Tu conductor llegó: {car}.",
        "s_arrived_ago": "Tu conductor llegó hace {ago} minutos: {car}.",
        "s_on_trip": "Vas en camino; llegas en {wait} más o menos.",
        "s_on_trip_no_eta": "Vas en camino.",
        "s_finished": "Llegaste.",
        "s_finished_fare": "Llegaste. El viaje costó {fare}.",
        "s_no_driver": "Uber no encontró conductor. ¿Lo intento otra vez?",
        "s_cancelled": "Tu viaje se canceló.",
        "s_gone": "Uber ya no muestra tu viaje; puede que se haya cancelado. Revisa la app de Uber.",
        "s_failed": "No veo el viaje en Uber, así que puede que no se haya pedido. Revisa la app de Uber.",
        "s_unknown": "Perdí el rastro del viaje. Revisa la app de Uber.",
        "no_trip": "No tienes ningún viaje ahora.",
        "pin": " Tu PIN es {pin}.",
        "cancel_ask_free": "¿Cancelo tu viaje? Ahora es gratis.",
        "cancel_ask_fee": "¿Cancelo tu viaje? Uber cobra {fee}.",
        "cancel_fee_now": "Cancelar ahora cuesta {fee}. ¿Lo cancelo igual?",
        "cancelled": "Cancelado.",
        "not_cancelled": "Listo, el viaje sigue.",
        "cancel_not_here": "Todavía no puedo cancelar desde aquí. Cancélalo en la app de Uber.",
        "no_trip_to_cancel": "No tienes ningún viaje para cancelar.",
        "announce": "Dile esto al usuario sobre su viaje de Uber, en una frase corta, nada más: {line}",
        "here": "donde estás",
        "joiner": " y ",
    },
}

_CURRENCY = {
    "en": {"COP": "pesos", "MXN": "pesos", "USD": "dollars", "EUR": "euros"},
    "es": {"COP": "pesos", "MXN": "pesos", "USD": "dólares", "EUR": "euros"},
}


def lang_of(language: str) -> str:
    return "es" if language.lower().startswith("es") else "en"


def say(key: str, language: str, **fields: Any) -> str:
    lines = _LINES[lang_of(language)]
    return lines[key].format(**fields)


def money(amount: int, currency: str, language: str) -> str:
    lang = lang_of(language)
    digits = f"{amount:,}"
    if lang == "es":
        digits = digits.replace(",", ".")
    word = _CURRENCY[lang].get(currency, currency)
    return f"{digits} {word}"


def car_text(car: Car | None, language: str) -> str:
    """ "white Chevrolet Spark, plate ABC 123" / "Chevrolet Spark blanco, placa ABC 123"."""
    if car is None:
        return "car" if lang_of(language) == "en" else "carro"
    plate = " ".join(_plate_groups(car.plate))
    model = " ".join(p for p in (car.make, car.model) if p)
    if lang_of(language) == "es":
        body = " ".join(p for p in (model, car.color.lower()) if p)
        return f"{body}, placa {plate}" if plate else body
    body = " ".join(p for p in (car.color.lower(), model) if p)
    return f"{body}, plate {plate}" if plate else body


def _plate_groups(plate: str) -> list[str]:
    """ "ABC123" said as "ABC 123": letters, then digits."""
    clean = "".join(c for c in plate.upper() if c.isalnum())
    if not clean:
        return []
    groups: list[str] = []
    for c in clean:
        if groups and groups[-1][-1].isdigit() == c.isdigit():
            groups[-1] += c
        else:
            groups.append(c)
    return groups


def minutes(n: int, language: str) -> str:
    """ "a minute" / "4 minutes"; "un minuto" / "4 minutos"."""
    es = lang_of(language) == "es"
    if n <= 1:
        return "un minuto" if es else "a minute"
    return f"{n} minutos" if es else f"{n} minutes"


def listing(names: list[str], language: str) -> str:
    joiner = _LINES[lang_of(language)]["joiner"]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + joiner + names[-1]


def tools(language: str) -> list[ToolDefinition]:
    if lang_of(language) == "es":
        return [
            ToolDefinition(
                "ride_quote",
                "Consulta el precio de un Uber desde donde está el usuario (la ubicación del "
                "reloj, que esta herramienta sabe y tú no) hasta un lugar, antes de pedirlo. "
                "Llámala en cuanto pida un Uber o un precio, con el destino como lo dijo "
                "('el aeropuerto', 'casa', una dirección): ella busca el más cercano a donde "
                "está. No preguntes cuál ni dónde está, y no supongas su ciudad por otras "
                "instrucciones. Si el resultado trae `choices` (varios lugares de ese tipo), "
                "di su `say` y espera; luego llámala otra vez con el que elija, tal como está "
                "en la lista. Primero di que lo estás buscando "
                "(puede tardar 20 segundos o más). Luego di el `say` del resultado tal cual y espera "
                "su respuesta. Nunca pide el carro.",
                {
                    "type": "object",
                    "properties": {
                        "destination": {
                            "type": "string",
                            "description": "Adónde va, con sus palabras: un lugar, una dirección o 'casa'.",
                        },
                        "ride_type": {
                            "type": "string",
                            "description": "El tipo de carro si lo pidió (Economy, Moto...).",
                        },
                        "pickup": {
                            "type": "string",
                            "description": "Dónde lo recogen, solo si lo dijo o si se lo preguntaste.",
                        },
                    },
                    "required": ["destination"],
                },
            ),
            ToolDefinition(
                "ride_book",
                "Pide el viaje cuyo precio acabas de decir, solo después de que el usuario "
                "contestó la pregunta del precio. Pasa sus palabras exactas en `answer`. Di el "
                "`say` del resultado.",
                {
                    "type": "object",
                    "properties": {"answer": {"type": "string"}},
                    "required": ["answer"],
                },
            ),
            ToolDefinition(
                "ride_status",
                "Cómo va el Uber del usuario: conductor, carro, placa, minutos. Di el `say` del "
                "resultado.",
                {"type": "object", "properties": {}},
            ),
            ToolDefinition(
                "ride_cancel",
                "Cancela el Uber del usuario. La primera llamada le pregunta si está seguro; "
                "llama otra vez con sus palabras exactas en `answer`. Di el `say` del resultado.",
                {"type": "object", "properties": {"answer": {"type": "string"}}},
            ),
        ]
    return [
        ToolDefinition(
            "ride_quote",
            "Price an Uber ride from where the user is now (the watch's location, which this "
            "tool knows and you don't) to a place, before booking. Call it as soon as they ask "
            "for an Uber or a price, with the destination as they said it ('the airport', "
            "'home', an address): it finds the one nearest to them. Don't ask which one or "
            "where they are, and don't assume their city from other instructions. If the "
            "result has `choices` (several places of that kind), say its `say` and wait; then "
            "call it again with the one they pick, exactly as listed. Say first "
            "that you're looking (it can take 20 seconds or more). Then "
            "say the result's `say` exactly as given and wait for the user's answer. Never "
            "books.",
            {
                "type": "object",
                "properties": {
                    "destination": {
                        "type": "string",
                        "description": "Where to, in the user's words: a place, an address or 'home'.",
                    },
                    "ride_type": {
                        "type": "string",
                        "description": "The kind of ride if they asked for one (Economy, Moto...).",
                    },
                    "pickup": {
                        "type": "string",
                        "description": "Where to be picked up, only if they said it or you asked.",
                    },
                },
                "required": ["destination"],
            },
        ),
        ToolDefinition(
            "ride_book",
            "Books the ride you just priced, only after the user answered the price question. "
            "Pass the user's own words as `answer`. Say the result's `say`.",
            {
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
            },
        ),
        ToolDefinition(
            "ride_status",
            "Where the user's Uber is now: driver, car, plate, minutes. Say the result's `say`.",
            {"type": "object", "properties": {}},
        ),
        ToolDefinition(
            "ride_cancel",
            "Cancel the user's Uber ride. The first call asks them to confirm; call again with "
            "their own words as `answer`. Say the result's `say`.",
            {"type": "object", "properties": {"answer": {"type": "string"}}},
        ),
    ]
