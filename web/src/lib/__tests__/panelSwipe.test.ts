// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { isSwipeRightDismiss, startsAtLeftEdge, SWIPE_EDGE_WIDTH } from '../panelSwipe';

describe('isSwipeRightDismiss', () => {
  it('closes on a rightward flick or a long rightward drag', () => {
    expect(isSwipeRightDismiss({ offset: { x: 60, y: 4 }, velocity: { x: 800, y: 20 } })).toBe(true);
    expect(isSwipeRightDismiss({ offset: { x: 160, y: 10 }, velocity: { x: 50, y: 0 } })).toBe(true);
  });

  it('keeps a fast upward scroll with a slight rightward drift', () => {
    // A thumb's arc during a vertical flick: velocity.x clears 300 px/s while
    // the gesture is still overwhelmingly vertical.
    expect(isSwipeRightDismiss({ offset: { x: 30, y: 180 }, velocity: { x: 420, y: 1200 } })).toBe(
      false,
    );
  });

  it('keeps a leftward or downward drag', () => {
    expect(isSwipeRightDismiss({ offset: { x: -140, y: 0 }, velocity: { x: -900, y: 0 } })).toBe(
      false,
    );
    expect(isSwipeRightDismiss({ offset: { x: 40, y: 160 }, velocity: { x: 100, y: 700 } })).toBe(
      false,
    );
  });
});

describe('startsAtLeftEdge', () => {
  it('takes the left-edge strip only', () => {
    expect(startsAtLeftEdge(0, 0)).toBe(true);
    expect(startsAtLeftEdge(SWIPE_EDGE_WIDTH, 0)).toBe(true);
    expect(startsAtLeftEdge(SWIPE_EDGE_WIDTH + 1, 0)).toBe(false);
  });

  it('measures from the panel, not the viewport', () => {
    expect(startsAtLeftEdge(120, 100)).toBe(true);
    expect(startsAtLeftEdge(130, 100)).toBe(false);
  });
});
