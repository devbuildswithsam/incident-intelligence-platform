// Validation for the sign-in, password and user forms (OPS-87), mirroring the
// backend's rules in backend/app/core/passwords.py. The backend checks again.

import { z } from 'zod'

import { ROLES } from '../types/auth'

const email = z.string().trim().min(3, 'Enter your email').max(100, 'At most 100 characters')

/** Same rules as passwords.check_strength() on the backend. */
export const newPassword = z
  .string()
  .min(12, 'Use at least 12 characters')
  .max(256, 'Use at most 256 characters')
  .refine((value) => new Set(value).size >= 4, 'Use more different characters')

export const signInSchema = z.object({
  email,
  password: z.string().min(1, 'Enter your password'),
})
export type SignInValues = z.input<typeof signInSchema>

export const changePasswordSchema = z
  .object({
    current: z.string().min(1, 'Enter your current password'),
    next: newPassword,
    repeat: z.string(),
  })
  .refine((values) => values.next === values.repeat, {
    message: "The passwords don't match",
    path: ['repeat'],
  })
export type ChangePasswordValues = z.input<typeof changePasswordSchema>

export const newUserSchema = z.object({
  email: email.refine((value) => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value), 'Not an email'),
  display_name: z.string().trim().max(100, 'At most 100 characters'),
  role: z.enum(ROLES),
  password: newPassword,
})
export type NewUserValues = z.input<typeof newUserSchema>
