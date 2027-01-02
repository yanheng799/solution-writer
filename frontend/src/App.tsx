import { App as AntdApp, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { HashRouter, Navigate, Route, Routes } from 'react-router-dom'
import { ProjectList } from './pages/ProjectList'
import { Workspace } from './pages/Workspace'
import { antdTheme } from './theme'

/** HashRouter：生产态 FastAPI 静态挂载 dist 无需 SPA fallback（§7.1） */
export default function App() {
  return (
    <ConfigProvider theme={antdTheme} locale={zhCN}>
      <AntdApp>
        <HashRouter>
          <Routes>
            <Route path="/" element={<ProjectList />} />
            <Route path="/projects/:pid" element={<Workspace />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </HashRouter>
      </AntdApp>
    </ConfigProvider>
  )
}
