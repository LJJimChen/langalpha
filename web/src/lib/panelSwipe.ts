/**
 * Whether a mobile panel drag that just ended counts as a swipe right to
 * dismiss it.
 *
 * The panel drags with `drag="x"`, but framer hands `onDragEnd` the pan's raw
 * two-axis offset and velocity. A fast upward scroll with a slight rightward
 * drift therefore arrives here with a large `velocity.x` (framer measures over
 * the last 100ms only), which used to close the panel mid-scroll. Require the
 * gesture to be predominantly horizontal, and the flick to be too, before
 * either the flick or the distance closes it.
 */
export function isSwipeRightDismiss(info: {
  offset: { x: number; y: number };
  velocity: { x: number; y: number };
}): boolean {
  const dx = info.offset.x;
  if (dx <= 0 || dx <= Math.abs(info.offset.y) * 1.5) return false;
  const flickedRight =
    info.velocity.x > 300 && info.velocity.x > Math.abs(info.velocity.y) * 1.5;
  return flickedRight || dx > 120;
}

/** The left-edge strip a swipe to close has to start in, as Safari's back gesture does. */
export const SWIPE_EDGE_WIDTH = 24;

/** Whether a touch that began at `clientX` started inside the panel's left edge. */
export function startsAtLeftEdge(clientX: number, panelLeft: number): boolean {
  return clientX - panelLeft <= SWIPE_EDGE_WIDTH;
}
