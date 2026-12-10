package org.huxley.keeper;

/** When an answer reopens the mic. Run by tests/run.sh. */
final class AnswerTest {
    private AnswerTest() {}

    static void run() {
        T.eq(Answer.asks("¿Llamo a María?"), true, "ends on a question");
        T.eq(Answer.asks("  ¿Quieres que lo intente?  "), true, "spaces around it");
        // Both said on the phone, 2026-12-09: the mic stayed shut.
        T.eq(Answer.asks("No lo encontré en el teléfono. ¿Podrías darme el nombre tal y como aparece "
                + "en tu lista? Con eso puedo volver a intentar la llamada."), true,
                "a question, then one more sentence");
        T.eq(Answer.asks("No encontré ese nombre. ¿Me lo repites? Sin eso, no puedo avanzar."), true,
                "a question, then a closing remark");
        T.eq(Answer.asks("¿Sabes qué? Hoy hace sol. Mañana llueve. Lleva paraguas."), false,
                "a question three sentences back is not one to answer");
        T.eq(Answer.asks("Son las diez y cuarto de la noche."), false, "a plain answer");
        // Said on the phone, 2026-12-10, after an unknown name: no question mark.
        T.eq(Answer.asks("No encontré un contacto con ese nombre. Repíteme el nombre una vez más, "
                + "por favor, y lo intentamos de nuevo."), true, "'repíteme' asks him to speak");
        T.eq(Answer.asks("Dime a quién quieres llamar."), true, "'dime'");
        T.eq(Answer.asks("Vale. Dígamelo otra vez, despacio."), true, "'dígamelo', accents ignored");
        T.eq(Answer.asks("Te digo la hora: son las diez."), false, "'digo' is not asking");
        T.eq(Answer.asks("Dimos la vuelta al parque. Fue bonito."), false, "'dimos' is not 'dime'");
        T.eq(Answer.asks("Listo, te lo recuerdo a las ocho. Se repite todos los días."), false,
                "'se repite' is about a reminder, not asking him");
        T.eq(Answer.asks("El recordatorio se repite cada lunes."), false, "'se repite' again");
        T.eq(Answer.asks("No te entendí. Repítelo, por favor."), true, "'repítelo'");
        T.eq(Answer.asks("Dime el nombre. Así lo busco en tu teléfono."), true,
                "a 'tell me' in the second-last sentence");
        T.eq(Answer.asks(""), false, "nothing");
        T.eq(Answer.asks(null), false, "no transcript");
    }
}
