/** Icon map shared by landing, sidebar and module pages. */
import {
  BarChart3,
  Briefcase,
  Building2,
  Code2,
  Cpu,
  Crosshair,
  LayoutDashboard,
  Mail,
  Magnet,
  Phone,
  Radar,
  Repeat2,
  ScanLine,
  Settings,
  Sparkles,
  Type,
  Workflow,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

export const moduleIcons: Record<string, LucideIcon> = {
  "business-intelligence": Radar,
  "lead-generation": Magnet,
  "lead-discovery": Crosshair,
  "email-intelligence": Mail,
  "phone-intelligence": Phone,
  "text-intelligence": Type,
  "job-intelligence": Briefcase,
  "company-intelligence": Building2,
  "data-extraction": ScanLine,
  "file-conversion": Repeat2,
  "ai-intelligence": Sparkles,
  "data-analytics": BarChart3,
  "distributed-processing": Cpu,
  "workflow-automation": Workflow,
  "developer-api": Code2,
  "saas-management": Settings,
};

export const overviewIcon = LayoutDashboard;
