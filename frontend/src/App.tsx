/** Application router. */
import { Route, Routes } from "react-router-dom";
import AppLayout from "./layouts/AppLayout";
import Landing from "./features/landing/Landing";
import Login from "./features/auth/Login";
import Register from "./features/auth/Register";
import Dashboard from "./features/dashboard/Dashboard";
import ModulePage from "./features/modules/ModulePage";
import ToolPage from "./features/tools/ToolPage";
import Billing from "./features/billing/Billing";
import NotFound from "./pages/NotFound";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route path="/app" element={<AppLayout />}>
        <Route index element={<Dashboard />} />
        <Route path="modules/:moduleId" element={<ModulePage />} />
        <Route path="tools/:toolId" element={<ToolPage />} />
        <Route path="billing" element={<Billing />} />
      </Route>
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
