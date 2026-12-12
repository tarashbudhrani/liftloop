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
      navKey="proposals"
      title="Test Proposals"
      headline="Geo tests, designed for you"
      body="When a channel's doubt range is too wide to act on, LiftLoop will draft a matched-market test — states, duration, and expected cost — for analyst and client approval. Coming in the next release."
      icon={soonIcons.proposals}
    />
  );
}
