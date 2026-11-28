import '@fontsource-variable/nunito'
import { createRoot } from 'react-dom/client'

// One bundle, two windows: the floating avatar, and the chat window (loaded with #chat).
// Dynamic imports so the chat window never loads the 3D models.
const root = createRoot(document.getElementById('root')!)
if (location.hash === '#chat') import('./Chat').then(({ Chat }) => root.render(<Chat />))
else import('./App').then(({ App }) => root.render(<App />))
