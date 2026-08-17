"use client"

import * as React from "react"
import { Popover as PopoverPrimitive } from "radix-ui"

import { cn } from "@/lib/utils"

/**
 * Menu — a small, sleek, accessible dropdown-menu primitive.
 *
 * A single trigger button that expands a smoothly-animated list of actions. Built on Radix
 * `Popover` (the house pattern already used by BrainSwitcher / ChatBrainSelector) so we inherit
 * portalling, click-outside-to-close, Escape-to-close, and focus-return-to-trigger for free; on top
 * of that we layer proper menu semantics — `aria-haspopup="menu"` on the trigger, `role="menu"` on
 * the surface, `role="menuitem"` on each option — and roving keyboard focus (↑/↓/Home/End move
 * between items, Enter/Space activate, Esc closes). No new dependency, no bespoke click-outside/focus
 * plumbing to get subtly wrong. Compose it:
 *
 *   <Menu>
 *     <MenuTrigger asChild><Button>Export</Button></MenuTrigger>
 *     <MenuContent>
 *       <MenuItem onSelect={runA}>…</MenuItem>
 *       <MenuItem onSelect={runB}>…</MenuItem>
 *     </MenuContent>
 *   </Menu>
 */

const MenuContext = React.createContext<{ setOpen: (open: boolean) => void } | null>(null)

function Menu({
  open,
  defaultOpen,
  onOpenChange,
  children,
  ...props
}: React.ComponentProps<typeof PopoverPrimitive.Root>) {
  const [internalOpen, setInternalOpen] = React.useState(defaultOpen ?? false)
  const isControlled = open !== undefined
  const actualOpen = isControlled ? open : internalOpen

  const setOpen = React.useCallback(
    (next: boolean) => {
      if (!isControlled) setInternalOpen(next)
      onOpenChange?.(next)
    },
    [isControlled, onOpenChange],
  )

  return (
    <MenuContext.Provider value={{ setOpen }}>
      <PopoverPrimitive.Root data-slot="menu" open={actualOpen} onOpenChange={setOpen} {...props}>
        {children}
      </PopoverPrimitive.Root>
    </MenuContext.Provider>
  )
}

function MenuTrigger({
  ...props
}: React.ComponentProps<typeof PopoverPrimitive.Trigger>) {
  // aria-haspopup="menu" overrides Radix Popover.Trigger's "dialog" default (spread after it), and
  // with `asChild` it merges onto the child button — so the trigger reads as a menu, not a dialog.
  return <PopoverPrimitive.Trigger data-slot="menu-trigger" aria-haspopup="menu" {...props} />
}

const ITEM_SELECTOR = '[role="menuitem"]:not([data-disabled="true"])'

function MenuContent({
  className,
  align = "start",
  sideOffset = 6,
  onKeyDown,
  onOpenAutoFocus,
  children,
  ...props
}: React.ComponentProps<typeof PopoverPrimitive.Content>) {
  const contentRef = React.useRef<HTMLDivElement>(null)

  const items = React.useCallback(
    () => Array.from(contentRef.current?.querySelectorAll<HTMLElement>(ITEM_SELECTOR) ?? []),
    [],
  )

  const focusAt = React.useCallback(
    (index: number) => {
      const els = items()
      if (els.length === 0) return
      const wrapped = ((index % els.length) + els.length) % els.length
      els[wrapped]?.focus()
    },
    [items],
  )

  const currentIndex = React.useCallback(() => {
    return items().indexOf(document.activeElement as HTMLElement)
  }, [items])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault()
        focusAt(currentIndex() + 1)
        break
      case "ArrowUp":
        e.preventDefault()
        focusAt(currentIndex() - 1)
        break
      case "Home":
        e.preventDefault()
        focusAt(0)
        break
      case "End":
        e.preventDefault()
        focusAt(items().length - 1)
        break
      default:
        break
    }
    onKeyDown?.(e)
  }

  return (
    <PopoverPrimitive.Portal>
      <PopoverPrimitive.Content
        ref={contentRef}
        data-slot="menu-content"
        role="menu"
        align={align}
        sideOffset={sideOffset}
        onKeyDown={handleKeyDown}
        onOpenAutoFocus={(e) => {
          // Land focus on the first enabled item so ↑/↓ rove from a known anchor (Radix would
          // otherwise focus the surface container, since our items are roving tabIndex=-1).
          e.preventDefault()
          focusAt(0)
          onOpenAutoFocus?.(e)
        }}
        className={cn(
          "z-50 min-w-[13rem] origin-(--radix-popover-content-transform-origin) overflow-hidden rounded-[var(--radius)] border border-line-strong bg-elevated p-1.5 text-foreground shadow-pop outline-hidden",
          "data-[side=bottom]:slide-in-from-top-1 data-[side=left]:slide-in-from-right-1 data-[side=right]:slide-in-from-left-1 data-[side=top]:slide-in-from-bottom-1",
          "data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95",
          className,
        )}
        {...props}
      >
        {children}
      </PopoverPrimitive.Content>
    </PopoverPrimitive.Portal>
  )
}

function MenuItem({
  className,
  onSelect,
  onClick,
  closeOnSelect = true,
  disabled,
  ...props
}: React.ComponentProps<"button"> & { onSelect?: () => void; closeOnSelect?: boolean }) {
  const ctx = React.useContext(MenuContext)
  return (
    <button
      type="button"
      role="menuitem"
      data-slot="menu-item"
      data-disabled={disabled ? "true" : undefined}
      disabled={disabled}
      // Roving focus: items are out of the Tab order and driven by MenuContent's arrow handling.
      tabIndex={-1}
      onClick={(e) => {
        onClick?.(e)
        onSelect?.()
        if (closeOnSelect) ctx?.setOpen(false)
      }}
      className={cn(
        "flex w-full items-center gap-3 rounded-[10px] px-2.5 py-2 text-left outline-none transition-colors",
        "hover:bg-surface-hover focus:bg-surface-hover focus-visible:bg-surface-hover",
        "disabled:pointer-events-none disabled:opacity-50",
        className,
      )}
      {...props}
    />
  )
}

export { Menu, MenuTrigger, MenuContent, MenuItem }
