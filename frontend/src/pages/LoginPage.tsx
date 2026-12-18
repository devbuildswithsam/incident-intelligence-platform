import { zodResolver } from '@hookform/resolvers/zod'
import { useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { Navigate, useNavigate, useSearchParams } from 'react-router'

import { ME_KEY, safeNext, useMeQuery } from '../auth/auth'
import { signInSchema, type SignInValues } from '../schemas/authForms'
import { signIn } from '../services/api'
import type { Me } from '../types/auth'

const FIRST_ADMIN_COMMAND =
  'docker compose exec backend python -m app.scripts.users create you@example.com --role admin'

/**
 * The sign-in page (OPS-87). On success the session cookie is set by the
 * backend (HttpOnly: this code never sees it), the cached "who am I" is
 * replaced, and the browser goes back to where it was heading.
 */
export function LoginPage() {
  const me = useMeQuery()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const next = safeNext(params.get('next'))
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<SignInValues>({
    resolver: zodResolver(signInSchema),
    defaultValues: { email: '', password: '' },
  })

  if (me.data && (!me.data.auth_enabled || me.data.user)) {
    return <Navigate to={next} replace /> // sign-in is off, or already signed in
  }

  const submit = handleSubmit(async (values) => {
    try {
      const user = await signIn(values.email.trim(), values.password)
      // Data cached for the previous user (or nobody) must not be shown.
      queryClient.clear()
      queryClient.setQueryData<Me>(ME_KEY, { auth_enabled: true, user })
      void navigate(next, { replace: true })
    } catch (error) {
      setError('root.server', {
        message: error instanceof Error ? error.message : 'Signing in failed',
      })
    }
  })

  return (
    <main className="page">
      <section className="narrow login">
        <h1>Sign in to Incident Intelligence</h1>
        {me.data?.needs_first_admin && (
          <div className="callout" role="note">
            <p>
              <strong>No users yet.</strong> Create the first admin on the server, then sign in:
            </p>
            <pre>{FIRST_ADMIN_COMMAND}</pre>
            <p className="muted">
              Or set <code>OPSPILOT_ADMIN_EMAIL</code> and <code>OPSPILOT_ADMIN_PASSWORD</code> in{' '}
              <code>.env</code> and restart the backend.
            </p>
          </div>
        )}
        <form
          className="incident-form"
          aria-label="Sign in"
          onSubmit={(event) => void submit(event)}
          noValidate
        >
          <div className="form-field">
            <label htmlFor="login-email">Email</label>
            <input
              id="login-email"
              type="email"
              autoComplete="username"
              aria-invalid={errors.email ? true : undefined}
              {...register('email')}
            />
            {errors.email && (
              <p className="form-error" role="alert">
                {errors.email.message}
              </p>
            )}
          </div>
          <div className="form-field">
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              aria-invalid={errors.password ? true : undefined}
              {...register('password')}
            />
            {errors.password && (
              <p className="form-error" role="alert">
                {errors.password.message}
              </p>
            )}
          </div>
          {errors.root?.server && (
            <p className="form-error" role="alert">
              {errors.root.server.message}
            </p>
          )}
          <div className="form-actions">
            <button type="submit" disabled={isSubmitting}>
              {isSubmitting ? 'Signing in…' : 'Sign in'}
            </button>
          </div>
        </form>
        <p className="muted">
          No account? An admin creates users on the Users page, or with{' '}
          <code>python -m app.scripts.users create</code>.
        </p>
      </section>
    </main>
  )
}
