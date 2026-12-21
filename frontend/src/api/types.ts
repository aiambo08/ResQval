/** Alias legibles sobre los tipos generados desde el OpenAPI del backend (`npm run gen:api`). */
import type { components } from './schema'

type S = components['schemas']

export type State = S['StateOut']
export type Incident = S['IncidentOut']
export type Actor = S['ActorOut']
export type Assignment = S['AssignmentOut']
export type Approval = S['ApprovalOut']
export type EventItem = S['EventOut']
export type Zone = S['ZoneOut']
export type Candidate = S['CandidateOut']
export type Session = S['SessionOut']
export type CommandResult = S['CommandResult']
export type TriagePreview = S['TriagePreview']
export type TelegramStatus = S['TelegramOut']
export type Backup = S['BackupOut']
export type RestoreResult = S['RestoreOut']
export type Venue = S['VenueOut']
export type VenueInput = S['Festival']
export type VenueSource = S['VenueSourceIn']
export type OsmPlace = S['OsmPlace']
export type Live = S['LiveOut']
export type ZoneLive = S['ZoneLiveOut']
export type StaffLive = S['StaffLiveOut']
export type CrowdAlert = S['CrowdAlertOut']
export type QuickReport = S['QuickReportOut']

export type Role = S['Role']
export type Category = S['Category']
export type AssignmentStatus = S['AssignmentStatus']
export type AssignmentAction = S['AssignmentAction']
export type ApprovalKind = S['ApprovalKind']
export type CloseReason = S['CloseReason']

type WithoutId<T> = T extends unknown ? Omit<T, 'command_id'> : never

/** Cualquier comando, sin `command_id` (lo añade `sendCommand`). */
export type CommandInput = WithoutId<
  | S['CreateIncident']
  | S['UpdateIncident']
  | S['AddNote']
  | S['CloseIncident']
  | S['ReopenIncident']
  | S['CreateActor']
  | S['UpdateActor']
  | S['InviteActor']
  | S['UnlinkTelegram']
  | S['Offer']
  | S['OfferNearest']
  | S['UpdateAssignment']
  | S['ProposeApproval']
  | S['DecideApproval']
>
