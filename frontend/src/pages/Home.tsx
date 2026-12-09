// Entry screen (no app chrome): choose the customer channel or the operations console.

import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, BadgeCheck, FileSearch, Headset, Scale, ShieldCheck, Users } from 'lucide-react'
import { AdminSignIn, CustomerPicker } from '../components/IdentityForms'
import { Badge } from '../components/ui'
import { useSession } from '../lib/session'

const PILLARS = [
  { icon: <FileSearch className="h-4 w-4" />, title: 'Every claim cited', text: 'Each sentence links to the policy line, account field or calculation behind it.' },
  { icon: <Scale className="h-4 w-4" />, title: 'Rules decide, AI words', text: 'Eligibility, fees and dates come from versioned rules, not from the model.' },
  { icon: <Headset className="h-4 w-4" />, title: 'People stay in the loop', text: 'Anything that needs action becomes a tracked request with the policy SLA.' },
  { icon: <BadgeCheck className="h-4 w-4" />, title: 'Traced and evaluated', text: 'Every answer is traced; releases pass a safety and quality gate.' },
]

export function HomePage() {
  const navigate = useNavigate()
  const { customer, admin } = useSession()
  return (
    <div className="grid grid-cols-1 min-h-full lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <section className="relative flex flex-col justify-between overflow-hidden bg-navy-950 px-8 py-10 text-slate-300 sm:px-12">
        <div aria-hidden className="pointer-events-none absolute -right-40 -top-40 h-96 w-96 rounded-full bg-brand-600/10 blur-3xl" />
        <div className="relative flex items-center gap-3">
          <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-brand-600 text-white">
            <ShieldCheck className="h-5 w-5" aria-hidden />
          </span>
          <span className="leading-tight">
            <span className="block text-lg font-semibold text-white">BankGuard AI</span>
            <span className="block text-xs text-navy-400">Card servicing intelligence</span>
          </span>
        </div>
        <div className="relative my-12 max-w-lg">
          <h1 className="text-3xl font-semibold leading-tight tracking-tight text-white sm:text-4xl">
            Grounded answers for credit‑card servicing.
          </h1>
          <p className="mt-4 text-[15px] leading-relaxed text-slate-400">
            A servicing assistant that answers only from approved policy and the customer&apos;s own record, explains every
            decline, and hands anything that needs action to the right team.
          </p>
          <ul className="mt-8 grid gap-5 sm:grid-cols-2">
            {PILLARS.map((p) => (
              <li key={p.title} className="flex gap-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-navy-800 text-brand-500">{p.icon}</span>
                <span>
                  <span className="block text-sm font-medium text-white">{p.title}</span>
                  <span className="block text-xs leading-relaxed text-slate-400">{p.text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-[11px] text-navy-400">
          Independent prototype with synthetic customers and policies. Not a production banking system.
        </p>
      </section>

      <section className="flex flex-col justify-center gap-6 bg-slate-50 px-6 py-10 sm:px-12">
        <div className="mx-auto w-full max-w-xl">
          <div className="mb-6 flex items-center gap-2">
            <Badge tone="amber" dot>Synthetic demo data</Badge>
          </div>
          <div className="rounded-[var(--radius-card)] border border-slate-200 bg-white p-6 shadow-[var(--shadow-raised)]">
            <div className="mb-4 flex flex-wrap items-start gap-3">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-brand-50 text-brand-700">
                <Headset className="h-5 w-5" aria-hidden />
              </span>
              <div className="flex-1">
                <h2 className="text-base font-semibold text-slate-900">Customer channel</h2>
                <p className="text-xs text-slate-500">Talk to the assistant as one of the synthetic customers.</p>
              </div>
              {customer && (
                <Link to="/assistant" className="flex items-center gap-1 text-xs font-medium text-brand-700 hover:underline">
                  Continue as {customer.name.split(' ')[0]} <ArrowRight className="h-3 w-3" aria-hidden />
                </Link>
              )}
            </div>
            <CustomerPicker compact onDone={() => navigate('/assistant')} />
          </div>

          <div className="mt-5 rounded-[var(--radius-card)] border border-slate-200 bg-white p-6 shadow-[var(--shadow-card)]">
            <div className="mb-4 flex items-start gap-3">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-navy-900 text-white">
                <Users className="h-5 w-5" aria-hidden />
              </span>
              <div>
                <h2 className="text-base font-semibold text-slate-900">Operations console</h2>
                <p className="text-xs text-slate-500">Monitoring, evaluations, policies, security lab and all requests.</p>
              </div>
            </div>
            {admin ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-brand-50/70 px-4 py-3">
                <span className="text-sm text-brand-800">Operations console is open in this tab.</span>
                <Link
                  to="/admin/observability"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-navy-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-navy-800"
                >
                  Open console <ArrowRight className="h-3 w-3" aria-hidden />
                </Link>
              </div>
            ) : (
              <AdminSignIn />
            )}
          </div>
          <p className="mt-4 text-center text-[11px] text-slate-500">
            Both sessions can be open at once: chat as a customer, then inspect the same request as operations.
          </p>
        </div>
      </section>
    </div>
  )
}
