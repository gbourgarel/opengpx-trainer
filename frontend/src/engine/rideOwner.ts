// Whose ride is kept in this browser: on a shared device it must only reach its rider's account.
import type { User } from '../api'

/** Whether the signed-in user (null: no accounts) may send a stored ride of `rider` (null or
 * absent: recorded without accounts, so the owner's). */
export function maySend(rider: number | null | undefined, user: User | null): boolean {
  if (rider == null) return user == null || user.is_owner
  return user?.id === rider
}
