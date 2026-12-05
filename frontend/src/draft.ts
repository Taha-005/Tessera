/** A text box's local draft against an auto-saved server value.
 *
 * Every edit gets a number; a save reports back which edit it carried. The server's value is taken only
 * when the box is not focused AND every edit has been saved, so a save's answer (which echoes the text as it
 * was when that save was sent) can never overwrite letters typed after it. */
export class DraftSync<T> {
  value: T
  focused = false
  private edits = 0
  private settled = 0

  constructor(value: T) {
    this.value = value
  }

  /** The user typed: keep it and return the edit number to send with the save. */
  edit(v: T): number {
    this.value = v
    return ++this.edits
  }

  /** A save carrying edit `seq` came back (success or failure). */
  saved(seq: number): void {
    this.settled = Math.max(this.settled, seq)
  }

  get dirty(): boolean {
    return this.settled < this.edits
  }

  /** A server value arrived: take it only when nothing local could be lost. Returns true if taken. */
  server(v: T): boolean {
    if (this.focused || this.dirty) return false
    this.value = v
    return true
  }
}
