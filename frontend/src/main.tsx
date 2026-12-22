import '@fontsource-variable/dm-sans'
import './styles.css'
import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import Admin from './Admin'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {/^\/admin\/?$/.test(window.location.pathname) ? <Admin /> : <App />}
  </React.StrictMode>,
)
