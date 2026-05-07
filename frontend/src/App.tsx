import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth/AuthContext";
import { Login, Signup } from "./auth/AuthPages";
import { BugReportBox } from "./components/BugReportBox";
import Browse from "./pages/Browse";
import Records from "./pages/Records";
import Writing from "./pages/Writing";
import Schedule from "./pages/Schedule";
import Practice from "./pages/Practice";
import About from "./pages/About";

function Nav() {
  const { user, logout } = useAuth();
  return (
    <nav className="nav">
      <span className="brand">辩论备赛</span>
      <NavLink to="/" end>语料库</NavLink>
      <NavLink to="/write">写稿</NavLink>
      <NavLink to="/schedule">日历</NavLink>
      <NavLink to="/practice">练习</NavLink>
      <NavLink to="/records">录入</NavLink>
      <NavLink to="/about">关于</NavLink>
      <span className="spacer" />
      {user ? (
        <>
          <span className="user">{user.email}</span>
          <button className="secondary" onClick={logout}>登出</button>
        </>
      ) : (
        <>
          <NavLink to="/login">登录</NavLink>
          <NavLink to="/signup">注册</NavLink>
        </>
      )}
    </nav>
  );
}

function Protected({ children }: { children: JSX.Element }) {
  const { user } = useAuth();
  if (!user) return <Navigate to="/login" replace />;
  return children;
}

export default function App() {
  return (
    <div className="app">
      <Nav />
      <Routes>
        <Route path="/" element={<Browse />} />
        <Route path="/write" element={<Writing />} />
        <Route path="/write/:id" element={<Writing />} />
        <Route path="/schedule" element={<Protected><Schedule /></Protected>} />
        <Route path="/practice" element={<Protected><Practice /></Protected>} />
        <Route path="/records" element={<Protected><Records /></Protected>} />
        <Route path="/about" element={<About />} />
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
      </Routes>
      <BugReportBox />
    </div>
  );
}
