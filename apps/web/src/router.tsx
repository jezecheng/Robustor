import { createBrowserRouter, Navigate } from 'react-router-dom'
import Layout from './ui/Layout'
import Upload from './pages/Upload'
import Library from './pages/Library'
import Console from './pages/Console'
import WrongBook from './pages/WrongBook'
import ProblemDetail from './pages/ProblemDetail'
import KnowledgeGraph from './pages/KnowledgeGraph'
import Analysis from './pages/Analysis'
import Export from './pages/Export'
import Settings from './pages/Settings'
import Jobs from './pages/Jobs'

export const router = createBrowserRouter([
  {
    path: '/',
    element: <Layout />,
    children: [
      { index: true, element: <Navigate to="/upload" replace /> },
      { path: 'upload', element: <Upload /> },
      { path: 'library', element: <Library /> },
      { path: 'console/:documentId', element: <Console /> },
      { path: 'problems', element: <WrongBook /> },
      { path: 'problems/:problemId', element: <ProblemDetail /> },
      { path: 'knowledge', element: <KnowledgeGraph /> },
      { path: 'analysis', element: <Analysis /> },
      { path: 'export', element: <Export /> },
      { path: 'jobs', element: <Jobs /> },
      { path: 'settings', element: <Settings /> },
    ],
  },
])
