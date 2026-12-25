import App from './App'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { applyHubTheme, getInitialHubTheme } from './lib/utils'

applyHubTheme(getInitialHubTheme())

const container = document.getElementById('root') as HTMLElement & {__appRoot?: ReturnType<typeof createRoot>}
const root = container.__appRoot ??= createRoot(container)
root.render(
  <StrictMode>
    <App />
  </StrictMode>,
)
