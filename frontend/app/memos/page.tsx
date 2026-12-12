import { ComingSoonPage, soonIcons } from "../components/coming-soon";

// Backend cold starts + company summaries must fit inside the function
// budget; without this the platform kills the render mid-stream and
// the loading skeleton never resolves.
export const maxDuration = 60;


export default function Page({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  return (
    <ComingSoonPage
      searchParams={searchParams}
      navKey="memos"
      title="Decision Memos"
      headline="Budget decisions, documented"
      body="Every test result becomes a one-page memo — effect, range, recommended budget move — grounded in the model and ready for finance. Coming in the next release."
      icon={soonIcons.memos}
    />
  );
}
