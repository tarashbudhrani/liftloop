import { ComingSoonPage, soonIcons } from "../components/coming-soon";

export default function Page({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  return (
    <ComingSoonPage
      searchParams={searchParams}
      navKey="proposals"
      title="Test Proposals"
      headline="Geo tests, designed for you"
      body="When a channel's doubt range is too wide to act on, LiftLoop will draft a matched-market test — states, duration, and expected cost — for analyst and client approval. Coming in the next release."
      icon={soonIcons.proposals}
    />
  );
}
