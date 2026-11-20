import os
import shutil
import re
try:
    import PyPDF2
except ImportError:
    import pypdf as PyPDF2
from striprtf.striprtf import rtf_to_text

class ClasificadorPrensa:
    def __init__(self, carpeta_origen, carpeta_destino, texto_guia):
        self.carpeta_origen = carpeta_origen
        self.carpeta_destino = carpeta_destino
        self.artistas_guia = self._extraer_artistas_del_texto(texto_guia)
        
    def _extraer_artistas_del_texto(self, texto):
        """Convierte el texto pegado en la app en una lista de palabras clave/artistas."""
        lineas = texto.split('\n')
        artistas = []
        for linea in lineas:
            linea_limpia = linea.strip()
            if linea_limpia:
                if '-' in linea_limpia:
                    artista = linea_limpia.split('-')[0].strip()
                    artistas.append(artista.lower())
                else:
                    artistas.append(linea_limpia.lower())
        return list(set(artistas))

    def _leer_contenido_archivo(self, ruta_archivo):
        """Extrae el texto de archivos PDF, RTF y TXT para buscar coincidencias."""
        texto = ""
        ext = ruta_archivo.lower().split('.')[-1]
        try:
            if ext == 'pdf':
                with open(ruta_archivo, 'rb') as f:
                    lector = PyPDF2.PdfReader(f)
                    for pagina in lector.pages[:2]:
                        texto += pagina.extract_text() + " "
            elif ext == 'rtf':
                with open(ruta_archivo, 'r', encoding='utf-8', errors='ignore') as f:
                    contenido = f.read()
                    texto = rtf_to_text(contenido)
            elif ext in ['txt', 'md']:
                with open(ruta_archivo, 'r', encoding='utf-8', errors='ignore') as f:
                    texto = f.read()
        except Exception as e:
            print(f"Error leyendo {ruta_archivo}: {e}")
        
        return texto.lower()

    def _limpiar_nombre_archivo(self, nombre_original):
        """Elimina los códigos y prefijos de las plataformas."""
        nombre_limpio = re.sub(r'prod_track-files_\d+_', '', nombre_original)
        nombre_limpio = re.sub(r'^(press_release_|album_cover_|extra_pictures_)', '', nombre_limpio, flags=re.IGNORECASE)
        return nombre_limpio.replace('-', ' ').strip()

    def _determinar_artista(self, nombre_archivo, nombre_carpeta, contenido_texto):
        """Cruza los datos del archivo, su carpeta y su contenido con el listado guía."""
        texto_combinado = f"{nombre_archivo} {nombre_carpeta} {contenido_texto}".lower()
        
        for artista in self.artistas_guia:
            if artista in texto_combinado:
                return artista.title()
                
        carpetas_ignoradas = ['groover', 'musosoup', 'descargas', 'downloads', 'info completa']
        if nombre_carpeta.lower() not in carpetas_ignoradas:
            artista_deducido = re.sub(r'[^a-zA-Z0-9\s]', '', nombre_carpeta).strip()
            if artista_deducido:
                return artista_deducido.title()
                
        return "Sin Clasificar"

    def procesar_archivos(self):
        """Ejecuta el escaneo, clasificación, renombrado y reubicación."""
        if not os.path.exists(self.carpeta_destino):
            os.makedirs(self.carpeta_destino)

        archivos_procesados = 0

        for raiz, _, archivos in os.walk(self.carpeta_origen):
            # Evitar procesar dentro de la carpeta destino si ya fue creada adentro
            if os.path.commonpath([os.path.abspath(raiz), os.path.abspath(self.carpeta_destino)]) == os.path.abspath(self.carpeta_destino) and raiz != self.carpeta_destino:
                continue

            nombre_carpeta_actual = os.path.basename(raiz)
            
            for archivo in archivos:
                ruta_completa = os.path.join(raiz, archivo)
                
                # Evitar duplicar archivos que ya están en la carpeta destino
                if os.path.commonpath([os.path.abspath(ruta_completa), os.path.abspath(self.carpeta_destino)]) == os.path.abspath(self.carpeta_destino):
                    continue

                contenido = self._leer_contenido_archivo(ruta_completa)
                artista = self._determinar_artista(archivo, nombre_carpeta_actual, contenido)
                
                carpeta_artista = os.path.join(self.carpeta_destino, artista)
                if not os.path.exists(carpeta_artista):
                    os.makedirs(carpeta_artista)
                
                nuevo_nombre = self._limpiar_nombre_archivo(archivo)
                ruta_destino = os.path.join(carpeta_artista, nuevo_nombre)
                
                contador = 1
                nombre_base, ext = os.path.splitext(nuevo_nombre)
                while os.path.exists(ruta_destino):
                    ruta_destino = os.path.join(carpeta_artista, f"{nombre_base}_{contador}{ext}")
                    contador += 1
                
                shutil.copy2(ruta_completa, ruta_destino)
                archivos_procesados += 1

        return archivos_procesados