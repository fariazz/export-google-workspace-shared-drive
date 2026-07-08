import os
import io
import json
import pickle
from datetime import datetime, timezone
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

CLIENT_SECRETS_FILE = "client_secret.json"
SCOPES = ['https://www.googleapis.com/auth/drive']
local_path = os.path.join(os.getcwd(), "exports")

if not os.path.exists(local_path):
    os.makedirs(local_path)

def get_google_auth_user_info():
    creds = None
    if os.path.exists('token.pickle'):
        with open('token.pickle', 'rb') as token:
            creds = pickle.load(token)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(CLIENT_SECRETS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.pickle', 'wb') as token:
            pickle.dump(creds, token)
    creds_json = creds.to_json()
    return json.loads(creds_json)

def sanitize_filename(filename):
    # Replace slashes and other problematic characters
    filename = filename.replace('<', '-').replace('>', '-').replace(':', '-').replace('"', '-').replace('/', '-').replace('\\', '-').replace('|', '-').replace('?', '-').replace('*', '-').replace('(', '-').replace(')', '-').replace(',', '-')
    filename = (filename[:255]) if len(filename) > 255 else filename
    return filename

def download_file(drive_service, file_id, file_name, local_folder_path, mime_type):
    file_name = sanitize_filename(file_name)

    # Mapping for Google Drive document types to Microsoft Office formats
    google_mime_map = {
        'application/vnd.google-apps.document': ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.docx'),
        'application/vnd.google-apps.spreadsheet': ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', '.xlsx'),
        'application/vnd.google-apps.presentation': ('application/vnd.openxmlformats-officedocument.presentationml.presentation', '.pptx'),
    }

    # Check if the file is a Google Docs type and needs conversion
    if mime_type in google_mime_map:
        mime_type_export, file_extension = google_mime_map[mime_type]
        request = drive_service.files().export_media(fileId=file_id, mimeType=mime_type_export)
    else:
        # Handle existing Microsoft Office files and other types
        if mime_type == 'application/vnd.openxmlformats-officedocument.wordprocessingml.document':
            file_extension = '.docx'
        elif mime_type == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':
            file_extension = '.xlsx'
        elif mime_type == 'application/vnd.openxmlformats-officedocument.presentationml.presentation':
            file_extension = '.pptx'
        else:
            file_extension = '.' + mime_type.split('/')[-1].split(';')[0] if '/' in mime_type else '.bin'
        
        request = drive_service.files().get_media(fileId=file_id)
    
    # Remove any existing extension from the file name
    file_name = os.path.splitext(file_name)[0]
    
    # Append the correct file extension
    file_name += file_extension
    
    file_path_with_extension = os.path.join(local_folder_path, file_name)
    os.makedirs(os.path.dirname(file_path_with_extension), exist_ok=True)

    # Check if the file already exists locally
    if os.path.exists(file_path_with_extension):
        print(f"File already exists, skipping download: {file_path_with_extension}")
        return  # Skip download if file exists

    try:
        file_data = io.BytesIO()
        downloader = MediaIoBaseDownload(file_data, request)
        done = False
        while not done:
            status, done = downloader.next_chunk()

        with open(file_path_with_extension, 'wb') as f:
            f.write(file_data.getvalue())
        print(f"File saved: {file_path_with_extension}")
    except Exception as e:
        print(f"Failed to download {file_name}. Error: {str(e)}")


def download_files_in_folder(drive_service, folder_id, local_folder_path, shared_drive_id, min_date=None):
    query = f"'{folder_id}' in parents and trashed=false"
    page_token = None
    while True:
        results = drive_service.files().list(
            q=query,
            spaces='drive',
            corpora='drive',
            driveId=shared_drive_id,
            includeItemsFromAllDrives=True,
            supportsAllDrives=True,
            fields="nextPageToken, files(id, name, mimeType, modifiedTime)",
            pageToken=page_token
        ).execute()

        items = results.get('files', [])
        for item in items:
            file_id = item['id']
            file_name = item['name']
            mime_type = item['mimeType']
            if mime_type == 'application/vnd.google-apps.folder':
                new_folder_path = os.path.join(local_folder_path, sanitize_filename(file_name))
                if not os.path.exists(new_folder_path):
                    os.makedirs(new_folder_path)
                download_files_in_folder(drive_service, file_id, new_folder_path, shared_drive_id, min_date)
            else:
                # Skip files last modified before the minimum date, if one was provided
                if min_date is not None:
                    modified_time = item.get('modifiedTime')
                    if modified_time is not None:
                        modified_dt = datetime.fromisoformat(modified_time.replace('Z', '+00:00'))
                        if modified_dt < min_date:
                            print(f"Skipping (modified {modified_dt.date()} < {min_date.date()}): {file_name}")
                            continue
                download_file(drive_service, file_id, file_name, local_folder_path, mime_type)

        page_token = results.get('nextPageToken')
        if not page_token:
            break

def download_shared_drive_files(shared_drive_id, min_date=None):
    creds = Credentials.from_authorized_user_info(info=get_google_auth_user_info())
    drive_service = build('drive', 'v3', credentials=creds)
    download_files_in_folder(drive_service, shared_drive_id, local_path, shared_drive_id, min_date)

if __name__ == "__main__":
    shared_drive_id = input("Enter your Shared Drive ID: ")
    min_date_input = input("Enter minimum last-modified date to download (yyyy-mm-dd), or leave blank for all files: ").strip()
    min_date = None
    if min_date_input:
        try:
            min_date = datetime.strptime(min_date_input, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            print("Invalid date format. Expected yyyy-mm-dd. Exiting.")
            raise SystemExit(1)
    download_shared_drive_files(shared_drive_id, min_date)
