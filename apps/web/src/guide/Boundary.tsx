/** Catches an error in one page, so the reader still has the top bar, plain words and a way on. */
import { Component, type ReactNode } from 'react'
import { Btn, CodeBlock, Notice } from './kit'

interface Props { children: ReactNode; /** Changing page clears the error. */ page: string }

interface State { error: Error | null; page: string }

export class Boundary extends Component<Props, State> {
  state: State = { error: null, page: this.props.page }
  static getDerivedStateFromError(error: Error) { return { error } }
  static getDerivedStateFromProps(props: Props, state: State) {
    return props.page === state.page ? null : { page: props.page, error: null }
  }
  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <div className="guide mx-auto w-full max-w-[900px] px-4 py-8 sm:px-6">
        <Notice tone="error" title="這一頁出了問題。" action={(
          <>
            <Btn tone="primary" icon="refresh" onClick={() => window.location.reload()}>再試一次</Btn>
            <Btn icon="home" href="#/start">回到起點</Btn>
          </>
        )}>
          <p>你的進度還在。先按「再試一次」。不行的話，回到起點。</p>
          <details className="mt-3">
            <summary className="flex min-h-[44px] cursor-pointer items-center font-bold text-info underline">給工程師看的訊息</summary>
            <CodeBlock code={String(error.message || error)} wrap />
          </details>
        </Notice>
      </div>
    )
  }
}
