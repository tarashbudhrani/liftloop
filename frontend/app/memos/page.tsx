import { ComingSoonPage, soonIcons } from "../components/coming-soon";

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
