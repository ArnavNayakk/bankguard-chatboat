// Application chrome. Two workspaces, each showing only its own pages:
//   Customer channel  - what a bank customer uses (assistant, their requests)
//   Operations console - what the bank's team uses (monitoring, quality, policies, security, all requests)
// Hidden navigation is a convenience; the server enforces every permission.

import { useEffect, useState, type ReactNode } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity,
  BookOpenCheck,
  ChevronsLeft,
  ChevronsRight,
  ClipboardList,
  FlaskConical,
  Headset,
  LogOut,
  MessageSquareText,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Users,
} from 'lucide-react'
import { useSession } from '../lib/session'
import { cn } from '../lib/format'
import { ErrorBoundary } from './ErrorBoundary'
import { Avatar, Badge, Card, IconButton } from './ui'
import { AdminSignIn, CustomerPicker } from './IdentityForms'
import { Drawer } from './Drawer'
import type { Role } from '../types/api'

type Workspace = 'customer' | 'operations'

interface NavItem {
  to: string
  label: string
  icon: ReactNode
}

const NAV: Record<Workspace, NavItem[]> = {
  customer: [
    { to: '/assistant', label: 'Assistant', icon: <MessageSquareText className="h-[18px] w-[18px]" /> },
    { to: '/requests', label: 'Service requests', icon: <ClipboardList className="h-[18px] w-[18px]" /> },
  ],
  operations: [
    { to: '/admin/observability', label: 'Monitoring', icon: <Activity className="h-[18px] w-[18px]" /> },
    { to: '/admin/evaluations', label: 'Evaluations', icon: <FlaskConical className="h-[18px] w-[18px]" /> },
    { to: '/admin/policies', label: 'Policies', icon: <BookOpenCheck className="h-[18px] w-[18px]" /> },
    { to: '/admin/security-lab', label: 'Security lab', icon: <ShieldAlert className="h-[18px] w-[18px]" /> },
    { to: '/admin/requests', label: 'All requests', icon: <ClipboardList className="h-[18px] w-[18px]" /> },
  ],
}

const TITLES: Record<string, string> = {
  '/assistant': 'Assistant',
  '/requests': 'Service requests',
  '/admin/observability': 'Monitoring',
  '/admin/evaluations': 'Evaluations',
  '/admin/policies': 'Policies',
  '/admin/security-lab': 'Security lab',
  '/admin/requests': 'All requests',
  '/admin/settings': 'Settings',
}

const COLLAPSE_KEY = 'bankguard.sidebar.collapsed' // a layout preference, not data

export function workspaceOf(pathname: string): Workspace {
  return pathname.startsWith('/admin') ? 'operations' : 'customer'
}

export function AppShell() {
  const { customer, admin, signOut } = useSession()
  const location = useLocation()
  const navigate = useNavigate()
  const workspace = workspaceOf(location.pathname)
  const [switcher, setSwitcher] = useState(false)
  // Saved preference first; otherwise start collapsed on narrow screens so content keeps the width.
  const [collapsed, setCollapsed] = useState(() => {
    const saved = localStorage.getItem(COLLAPSE_KEY)
    return saved === null ? window.innerWidth < 1280 : saved === '1'
  })
  useEffect(() => localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0'), [collapsed])

  const title = TITLES[location.pathname] ?? 'BankGuard AI'

  return (
    <div className="flex h-full">
      <aside
        className={cn(
          'flex shrink-0 flex-col bg-navy-950 text-slate-300 transition-[width] duration-200',
          collapsed ? 'w-[68px]' : 'w-60',
        )}
        aria-label="Main navigation"
      >
        <NavLink to="/" className="flex h-16 items-center gap-3 px-4" title="BankGuard AI home">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-brand-600 text-white shadow-lg shadow-brand-900/30">
            <ShieldCheck className="h-5 w-5" aria-hidden />
          </span>
          {!collapsed && (
            <span className="leading-tight">
              <span className="block text-[15px] font-semibold text-white">BankGuard AI</span>
              <span className="block text-[11px] text-navy-400">Card servicing intelligence</span>
            </span>
          )}
        </NavLink>

        <div className={cn('px-3 pb-2 pt-1', collapsed && 'px-2')}>
          <div
            role="tablist"
            aria-label="Workspace"
            className={cn('grid gap-1 rounded-lg bg-navy-900 p-1', collapsed ? 'grid-cols-1' : 'grid-cols-2')}
          >
            {(
              [
                ['customer', 'Customer', <Headset key="c" className="h-4 w-4" />, '/assistant'],
                ['operations', 'Operations', <Users key="o" className="h-4 w-4" />, '/admin/observability'],
              ] as Array<[Workspace, string, ReactNode, string]>
            ).map(([ws, label, icon, to]) => (
              <button
                key={ws}
                type="button"
                role="tab"
                aria-selected={workspace === ws}
                title={`${label} workspace`}
                onClick={() => navigate(to)}
                className={cn(
                  'flex items-center justify-center gap-1.5 rounded-md py-1.5 text-xs font-medium transition-colors',
                  workspace === ws ? 'bg-navy-700 text-white shadow-sm' : 'text-navy-400 hover:text-white',
                )}
              >
                {icon}
                {!collapsed && label}
              </button>
            ))}
          </div>
        </div>

        <nav className="scroll-dark flex-1 overflow-y-auto px-3 py-3" aria-label={workspace === 'customer' ? 'Customer channel' : 'Operations console'}>
          {!collapsed && (
            <div className="px-2 pb-2 text-[10px] font-semibold uppercase tracking-[0.12em] text-navy-400">
              {workspace === 'customer' ? 'Customer channel' : 'Operations console'}
            </div>
          )}
          <ul className="flex flex-col gap-0.5">
            {NAV[workspace].map((item) => (
              <li key={item.to}>
                <SideLink item={item} collapsed={collapsed} />
              </li>
            ))}
          </ul>
        </nav>

        <div className="border-t border-white/5 px-3 py-3">
          {workspace === 'operations' && (
            <SideLink
              item={{ to: '/admin/settings', label: 'Settings', icon: <Settings className="h-[18px] w-[18px]" /> }}
              collapsed={collapsed}
            />
          )}
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            className="mt-1 flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-sm text-navy-400 hover:bg-navy-900 hover:text-white"
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed ? <ChevronsRight className="h-[18px] w-[18px]" /> : <ChevronsLeft className="h-[18px] w-[18px]" />}
            {!collapsed && 'Collapse'}
          </button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-16 shrink-0 items-center justify-between gap-4 border-b border-slate-200 bg-white px-4 sm:px-6">
          <div className="min-w-0">
            <div className="truncate text-[11px] font-medium uppercase tracking-wider text-slate-400">
              {workspace === 'customer' ? 'Customer channel' : 'Operations console'}
            </div>
            <div className="truncate text-base font-semibold text-slate-900">{title}</div>
          </div>
          <div className="flex items-center gap-2 sm:gap-3">
            <Badge tone="amber" dot title="Every customer, account and service request here is synthetic" className="hidden md:inline-flex">
              Synthetic demo data
            </Badge>
            {workspace === 'customer' ? (
              customer ? (
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => setSwitcher(true)}
                    className="flex items-center gap-2 rounded-lg px-2 py-1 text-left hover:bg-slate-100"
                    aria-label={`Signed in as ${customer.name}. Switch customer`}
                  >
                    <Avatar name={customer.name} size="sm" />
                    <span className="hidden leading-tight sm:block">
                      <span className="block text-sm font-medium text-slate-800">{customer.name}</span>
                      <span className="block text-[11px] text-slate-500">
                        {customer.customerId} · {customer.cardProduct}
                      </span>
                    </span>
                  </button>
                  <IconButton label="Sign out customer" onClick={() => void signOut('customer')}>
                    <LogOut className="h-4 w-4" />
                  </IconButton>
                </div>
              ) : null
            ) : admin ? (
              <div className="flex items-center gap-1">
                <Badge tone="violet">Operations admin</Badge>
                <IconButton label="Sign out admin" onClick={() => void signOut('admin')}>
                  <LogOut className="h-4 w-4" />
                </IconButton>
              </div>
            ) : null}
          </div>
        </header>
        <main className="scroll-thin min-h-0 flex-1 overflow-y-auto">
          <ErrorBoundary resetKey={location.pathname}>
            <Outlet />
          </ErrorBoundary>
        </main>
      </div>

      <Drawer open={switcher} onOpenChange={setSwitcher} title="Switch customer" description="Synthetic customers only. Each choice opens a new, separate session.">
        <CustomerPicker onDone={() => setSwitcher(false)} />
      </Drawer>
    </div>
  )
}

function SideLink({ item, collapsed }: { item: NavItem; collapsed: boolean }) {
  return (
    <NavLink
      to={item.to}
      title={collapsed ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          'relative flex items-center gap-3 rounded-lg px-2.5 py-2 text-sm transition-colors',
          isActive ? 'bg-navy-800 font-medium text-white' : 'text-slate-400 hover:bg-navy-900 hover:text-white',
          collapsed && 'justify-center',
        )
      }
    >
      {({ isActive }) => (
        <>
          {isActive && <span className="absolute inset-y-1.5 left-0 w-[3px] rounded-r bg-brand-500" aria-hidden />}
          <span aria-hidden className={cn(isActive && 'text-brand-500')}>
            {item.icon}
          </span>
          {!collapsed && <span>{item.label}</span>}
        </>
      )}
    </NavLink>
  )
}

/** Shows the page only with the right session. This is a convenience: the server enforces every permission. */
export function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const { customer, admin } = useSession()
  const ok = role === 'customer' ? customer !== null : admin !== null
  if (ok) return <>{children}</>
  return (
    <div className="mx-auto max-w-2xl px-6 py-12">
      <Card
        title={role === 'customer' ? 'Choose a demo customer to continue' : 'Admin sign-in required'}
        subtitle={role === 'customer' ? 'The customer channel acts for one customer at a time.' : 'The operations console needs an admin session.'}
      >
        {role === 'customer' ? <CustomerPicker /> : <AdminSignIn />}
      </Card>
    </div>
  )
}
