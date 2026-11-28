// Local voice/chat commands handled without asking Claude.

// Any phrasing that asks Dev to dance ("show me how you dance", "bust a move", "let's see your moves")
// counts, unless it's about dancing in general ("find dance classes", "how do I dance salsa"),
// a negation ("don't dance"), or a request to play/open something.
const DANCE_WORD = /\b(danc(e|es|ing|er)|boogie|groove|grooving|bust (a|some) moves?|(your|some|any|those|the) (dance )?moves|shake (it|that|your)|twerk|jig)\b/i
const NOT_FOR_ME =
  /\b(class(es)?|lessons?|music|songs?|playlist|floor|studio|school|videos?|competition|festival|tickets?|near me|history|tango|salsa|ballet|hip hop|waltz)\b|\b(don'?t|do not|never|stop|quit|no more)\b|^\W*(find|search|look up|google|play|open|put on|what|who|where|when|which|why|teach|learn|define)\b|\bhow (do|can|should|would) (i|we|one|people)\b/i

// Praise and "die" only count as short standalone utterances, so "good job, now open Spotify"
// or "how did Napoleon die" still go to Claude (die also quits the app, so be strict).
const PRAISE = /\b((good|great|nice|awesome|amazing|excellent|brilliant) (job|work|one)|well done|nicely done|way to go|you'?re (awesome|amazing|the best))\b/i
const DIE = /\b(die|dies|pew|drop dead|play dead|you'?re dead|bang)\b/i
const QUESTION = /^\W*(how|why|what|who|where|when|which|did|does|do|is|are|can|could|would|will|find|search|play(?! dead)|open)\b|\?\s*$/i
const short = (text: string, max: number) => text.split(/\s+/).filter(Boolean).length <= max

export const isDanceCommand = (text: string) => DANCE_WORD.test(text) && !NOT_FOR_ME.test(text)
export const isPraise = (text: string) => short(text, 7) && PRAISE.test(text) && !QUESTION.test(text)
export const isDieCommand = (text: string) => short(text, 6) && DIE.test(text) && !QUESTION.test(text) && !/\b(don'?t|do not|never)\b/i.test(text)
