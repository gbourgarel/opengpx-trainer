/** Hosted version: what is stored about a user, and who sees it. */
export function PrivacyNotice() {
  return (
    <details className="privacy">
      <summary>Your data</summary>
      <p>This server keeps your profile (weight, FTP, heart-rate thresholds), your routes and workouts, and your rides, heart rate included. Its administrator can read them, and keeps backups.</p>
      <p>Map and terrain providers see which areas your browser displays; Open-Meteo gets the location of a route when its weather is asked; intervals.icu is only contacted if you enter your API key.</p>
      <p>One cookie keeps you signed in. In the Profile tab you can download your data or delete your account.</p>
    </details>
  )
}
