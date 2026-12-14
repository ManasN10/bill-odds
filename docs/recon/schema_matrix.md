| File | Legacy (2022-2024) columns | New LIS blob (2024-2027) columns | Differences |
|---|---|---|---|
| Amendments | BILL_NUMBER, TXT_DOCID [20221, 20231, 20241, 20242] | BILL_NUMBER, TXT_DOCID [20242, 20251, 20261, 20262, 20271] | same |
| Bills | Bill_id, Bill_description, Patron_id, Patron_name, Last_house_committee_id, Last_house_action, ... (41 columns) [20221, 20231, 20241, 20242] | Bill_id, Bill_description, Patron_id, Patron_name, Last_house_committee_id, Last_house_action, ... (41 columns) [20241, 20242, 20251, 20261, 20262, 20271] | same |
| CiBillSubjects | Bill_Number, Subject_Name, Subject_Id [20221, 20231, 20241] | (absent) | legacy only |
| CiParentChildSubjects | Parent_Subject, P_Subject_Id, Child_Subject, C_Subject_Id [20221, 20231, 20241] | (absent) | legacy only |
| CommitteeMembers | CMB_COMNO, CMB_MBRNO [20221, 20231, 20241, 20242] | CMB_COMNO, CMB_MBRNO [20242, 20251, 20261, 20262, 20271] | same |
| Committees | CHAMBER, COM_NAME, COM_COMNO [20221, 20231, 20241, 20242] | CHAMBER, COM_NAME, COM_COMNO [20241, 20242, 20251, 20261, 20262, 20271] | same |
| Docket | Com_no, Doc_date, Doc_no, Bill_no [20221, 20231, 20241, 20242] | Com_no, Doc_date, Doc_no, Bill_no [20242, 20251, 20261] | same |
| FiscalImpactStatements | HST_BILNO, HST_REFID [20221, 20231, 20241, 20242] | HST_BILNO, HST_REFID, HST_URL [20241, 20251, 20261] | added `HST_URL` |
| History | Bill_id, History_date, History_description, History_refid [20221, 20231, 20241, 20242] | Bill_id, History_date, History_description, History_refid [20241, 20242, 20251, 20261, 20262, 20271] | same |
| Members | MBR_HOU, MBR_MBRNO, MBR_NAME, MBR_MBRID [20221, 20231, 20241, 20242] | MBR_HOU, MBR_MBRNO, MBR_NAME [20241, 20242, 20251, 20261, 20262, 20271] | dropped `MBR_MBRID` |
| Section | Bill_Number, CodeSection, Subjects [20221, 20231, 20241, 20242] | (absent) | legacy only |
| Sponsors | MEMBER_NAME, MEMBER_ID, BILL_NUMBER, PATRON_TYPE [20221, 20231, 20241, 20242] | MEMBER_NAME, MEMBER_ID, BILL_NUMBER, PATRON_TYPE [20241, 20242, 20251, 20261, 20262, 20271] | same |
| SubCommitteeMembers | CHAMBER, COMMITTE_NUMBER, SUBCOMMITTEE_NUMBER, MEMBER_NUMBER [20221, 20231, 20241, 20242] | CHAMBER, COMMITTEE_NUMBER, SUBCOMMITTEE_NUMBER, MEMBER_NUMBER [20242, 20251, 20261, 20262, 20271] | renamed `COMMITTE_NUMBER` -> `COMMITTEE_NUMBER` |
| Subdocket | Com_no, Sub_no, Doc_date, Bill_no [20221, 20231, 20241, 20242] | Com_no, Sub_no, Doc_date, Bill_no [20251, 20261] | same |
| Summaries | SUM_BILNO, SUMMARY_DOCID, SUMMARY_TYPE, SUMMARY_TEXT [20221, 20231, 20241, 20242] | SUM_BILNO, SUMMARY_DOCID, SUMMARY_TYPE, SUMMARY_TEXT [20241, 20242, 20251, 20261, 20262, 20271] | same |
| Vote | (no header) vote_id, then member_id, vote pairs; width varies by row | (no header) same layout; first line is a stray token such as `10458X` | headerless in both eras; vote ids change format (see Data quality) |
| VoteStatements | Bill_ID, History_RefID, Vote_Date, Legislator_ID, Recorded_Vote, Vote_Statement [20221, 20231, 20241, 20242] | Bill_ID, History_RefID, Vote_Date, Legislator_ID, Recorded_Vote, Vote_Statement [20241, 20242, 20251, 20261, 20262] | same |
