// Translation functions of the extension, set by extension.js at enable (Extension.gettext and Extension.ngettext of
// the "omnishell" domain declared in metadata.json). Modules import them from here and not from the Shell: until
// enable, and in plain gjs (tests/test_logic.js), msgids are shown as they are.
let translate = msgid => msgid;
let translatePlural = (msgid, msgidPlural, n) => n === 1 ? msgid : msgidPlural;

// Text typed by the person or read from Google (a search query, a task title, a list name) put inside a translated
// sentence: wrapped in a first-strong isolate (U+2068 ... U+2069) so that its own direction decides how it is drawn and
// neither bends the punctuation of a sentence in the other direction. Invisible when both agree.
export function bidiIsolate(text) {
    return text ? `\u2068${text}\u2069` : '';
}

export function setGettext(gettext, ngettext) {
    translate = gettext;
    translatePlural = ngettext;
}

export const _ = msgid => translate(msgid);
export const ngettext = (msgid, msgidPlural, n) => translatePlural(msgid, msgidPlural, n);

// Named placeholders of a translated string: format('Open {url}', {url}). A function replacement, so that "$&" or "$1"
// in a value (a search query) is inserted as it is typed.
export function format(template, values) {
    return template.replace(/\{(\w+)\}/g, (match, key) => key in values ? String(values[key]) : match);
}
