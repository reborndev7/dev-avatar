// Run: node scripts/check-commands.ts
import assert from 'node:assert'
import { isDanceCommand, isDieCommand, isPraise } from '../src/commands.ts'

for (const yes of ['Dance.', 'dance', ' Dance! ', 'Dev, dance for me.', 'Dev dance', 'Can you dance?', 'Could you do a dance please?',
  "Let's dance!", 'Please dance', 'Do a little dance', 'Show me your dance', 'Hey Dev, dance again!', 'Dancing!',
  'Show me how you dance.', 'Show me how you dance', 'How do you dance?', 'Can I see you dance?', 'I want to see you dancing',
  'Bust a move!', "Let's see your moves", 'Show me your dance moves', 'Time to boogie', 'Do you know how to dance?',
  'Are you able to dance', 'Give us a dance, Dev', 'Dance like nobody is watching', 'Shake it!', 'Do your little dance thing',
  "I'd love to watch you dance", 'Got any moves?'])
  assert(isDanceCommand(yes), `should dance: ${yes}`)
for (const no of ['Find dance classes near me', 'What is the best dance music?', 'Open the dance playlist in Spotify',
  'Who invented the dance floor', 'Play some music', '', 'How do I dance salsa?', "Don't dance", 'Stop dancing',
  'Search for dance videos', 'Teach me to dance', 'Where can I learn to dance?', 'Book tickets for the dance show'])
  assert(!isDanceCommand(no), `should not dance: ${no}`)
for (const yes of ['Good job', 'Good job!', 'Great job, Dev', 'Nice work.', 'Well done Dev', "You're awesome", 'Nice one!', 'Oh good job buddy'])
  assert(isPraise(yes) && !isDanceCommand(yes) && !isDieCommand(yes), `should agree: ${yes}`)
for (const no of ['Good job, now open Spotify and play my liked songs', 'Was that a good job?', 'Find a good job near me'])
  assert(!isPraise(no), `should not agree: ${no}`)
for (const yes of ['Die!', 'die', 'Pew pew', 'pew pew pew!', 'Drop dead', 'Play dead', "Bang bang, you're dead", 'Dev, die'])
  assert(isDieCommand(yes) && !isDanceCommand(yes), `should die: ${yes}`)
for (const no of ['How did Napoleon die?', "Don't die", 'Why do stars die', 'Play Die Hard on Netflix', 'Open the Die Antwoord playlist',
  'Search for the song bang bang by Jessie J', 'Dance'])
  assert(!isDieCommand(no), `should not die: ${no}`)
console.log('commands ok')
