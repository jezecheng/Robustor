import { createBrowserRouter } from 'react-router-dom'
import Layout from './ui/Layout'
import { RequireRole, RoleHome } from './ui/RequireRole'
import Login from './pages/Login'
import Upload from './pages/Upload'
import Review from './pages/Review'
import ReviewDetail from './pages/ReviewDetail'
import Library from './pages/Library'
import ProblemDetail from './pages/ProblemDetail'
import KnowledgeGraph from './pages/KnowledgeGraph'
import Analysis from './pages/Analysis'
import Export from './pages/Export'
import Settings from './pages/Settings'
import Jobs from './pages/Jobs'
import AiUsage from './pages/AiUsage'
import RequestDebug from './pages/RequestDebug'
import Users from './pages/Users'
import Prompts from './pages/Prompts'
import MyProblems from './pages/MyProblems'
import PickProblems from './pages/PickProblems'

export const router = createBrowserRouter([
  // 登录页（无 Layout）
  { path: '/login', element: <Login /> },
  
  // 主应用（带 Layout）
  {
    path: '/',
    element: <Layout />,
    children: [
      { index: true, element: <RoleHome /> },
      
      // 管理员页面
      {
        element: <RequireRole roles={['admin']} />,
        children: [
          { path: 'upload', element: <Upload /> },
          { path: 'review', element: <Review /> },
          { path: 'review/:documentId', element: <ReviewDetail /> },
          { path: 'jobs', element: <Jobs /> },
          { path: 'library', element: <Library /> },
          { path: 'knowledge', element: <KnowledgeGraph /> },
          { path: 'users', element: <Users /> },
          { path: 'prompts', element: <Prompts /> },
          { path: 'ai-usage', element: <AiUsage /> },
          { path: 'debug/requests/:requestId', element: <RequestDebug /> },
          { path: 'settings', element: <Settings /> },
        ],
      },
      
      // 用户页面
      { path: 'my-problems', element: <MyProblems /> },
      { path: 'pick-problems', element: <PickProblems /> },
      { path: 'analysis', element: <Analysis /> },
      { path: 'export', element: <Export /> },
      
      // 共用页面
      { path: 'problems/:problemId', element: <ProblemDetail /> },
    ],
  },
])
