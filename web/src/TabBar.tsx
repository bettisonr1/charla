/** Bottom navigation shared by the chat list and the progress dashboard. */
export default function TabBar({ current }: { current: 'chats' | 'progress' }) {
  return (
    <nav className="tabbar" aria-label="Main">
      <a href="#" aria-current={current === 'chats' ? 'page' : undefined}>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M21 12a8 8 0 0 1-11.6 7.1L3 21l1.9-5.4A8 8 0 1 1 21 12z" />
        </svg>
        Chats
      </a>
      <a href="#dashboard" aria-current={current === 'progress' ? 'page' : undefined}>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M4 20V10M10 20V4M16 20v-8M22 20H2" />
        </svg>
        Progress
      </a>
    </nav>
  )
}
