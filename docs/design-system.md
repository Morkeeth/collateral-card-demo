# Stock Desk design system

Start with the user's decision. The replay pairs the amount requested with what the desk allows. The loan desk leads with a sample borrower or the visitor's own loans. The weekend view leads with the loan's health during the price freeze. Evidence leads with the receipt for the replay.

| Role | Token or component |
| --- | --- |
| Type | Bricolage Grotesque. Use display for the screen's headline, value for a decision or amount, body for prose and small for labels. Use tabular figures for amounts and health. |
| Spacing | Use the shared 8, 16, 24, 32, 48 and 64 px steps. The content width is 70 rem with a responsive gutter. |
| Surface | White for the page, pale slate for controls and charts, pale Base blue for the spend decision. |
| Color | Ink for reading. Base blue for the primary action and hours below the owner's floor. Red for refusal, input errors and estimated health below 1.00. Pair state colors with words. |
| Actions | Use `.desk-button` for the main action and `.desk-button.secondary` for a secondary control. Use a text link for supporting navigation. Preserve the visible focus outline. |
| Data | The spend ticket pairs input and result. Loan rows link to the hourly price chart. Tables and links carry the underlying evidence. |

Update the shared tokens in `design.css`. The two page stylesheets use those tokens for their layouts. Keep replay, live reads and testnet activity labelled at the point where they appear.
