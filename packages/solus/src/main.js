import { createApp } from 'vue'
import { registerWorker } from './pwa'
import App from './App.vue'
import './style.css'
// The installed app and its offline shell live under /solus/, with the slash.
if (location.pathname === '/solus') history.replaceState(null, '', '/solus/' + location.search + location.hash)
createApp(App).mount('#app')
registerWorker()
