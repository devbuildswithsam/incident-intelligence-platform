import { ApiTokensPanel } from '../components/ApiTokensPanel'
import { zodResolver } from '@hookform/resolvers/zod'
import { useQueryClient } from '@tanstack/react-query'
import { useForm } from 'react-hook-form'
import { useNavigate } from 'react-router'

import { ME_KEY, useMe } from '../auth/auth'
import { changePasswordSchema, type ChangePasswordValues } from '../schemas/authForms'
import { changeOwnPassword } from '../services/api'
import type { Me } from '../types/auth'

/** Your account: who you are, and changing your password (OPS-87). */
export function AccountPage() {
  const me = useMe()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<ChangePasswordValues>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { current: '', next: '', repeat: '' },
  })

  if (!me?.auth_enabled || !me.user) {
    return (
      <section className="narrow">
        <h1>Account</h1>
        <p className="muted">Sign-in is off (AUTH_ENABLED=false), so there are no accounts.</p>
      </section>
    )
  }

  const submit = handleSubmit(async (values) => {
    try {
      await changeOwnPassword(values.current, values.next)
      // The backend ended every session, this one too: sign in again.
      queryClient.clear()
      queryClient.setQueryData<Me>(ME_KEY, { auth_enabled: true, user: null })
      void navigate('/login', { replace: true })
    } catch (error) {
      setError('root.server', {
        message: error instanceof Error ? error.message : 'Changing the password failed',
      })
    }
  })

  const passwordField = (name: keyof ChangePasswordValues, label: string, auto: string) => (
    <div className="form-field">
      <label htmlFor={`account-${name}`}>{label}</label>
      <input
        id={`account-${name}`}
        type="password"
        autoComplete={auto}
        aria-invalid={errors[name] ? true : undefined}
        {...register(name)}
      />
      {errors[name] && (
        <p className="form-error" role="alert">
          {errors[name].message}
        </p>
      )}
    </div>
  )

  return (
    <section className="narrow">
      <h1>Account</h1>
      <dl className="panel">
        <dt>Name</dt>
        <dd>{me.user.display_name}</dd>
        <dt>Email</dt>
        <dd>{me.user.email}</dd>
        <dt>Role</dt>
        <dd>{me.user.role}</dd>
      </dl>
      <h2>Change your password</h2>
      <form
        className="incident-form"
        aria-label="Change your password"
        onSubmit={(event) => void submit(event)}
        noValidate
      >
        {passwordField('current', 'Current password', 'current-password')}
        {passwordField('next', 'New password (12+ characters)', 'new-password')}
        {passwordField('repeat', 'New password again', 'new-password')}
        {errors.root?.server && (
          <p className="form-error" role="alert">
            {errors.root.server.message}
          </p>
        )}
        <p className="muted">Changing it signs you out everywhere, here too.</p>
        <div className="form-actions">
          <button type="submit" disabled={isSubmitting}>
            Change password
          </button>
        </div>
      </form>
      <ApiTokensPanel />
    </section>
  )
}
